#!/usr/bin/env python3
"""
Camera Trap Image Timestamp Corrector
Fixes incorrect EXIF timestamps in game camera images while preserving time intervals.
This version helps to address the issue I encountered with the earlier script when I was getting the error 
"Error writing /Volumes/ThunderBay/NoCoWild-Images/2026_Game_Camera_Photos/Raw/C083_SD114 copy/C083_SD114_20261128145812_IMG_0369.JPG: "dump" got wrong type of exif value.
41988 in Exif IFD. Got as <class 'int'>.
✗ C083_SD114_20261128145812_IMG_0369.JPG: Failed to update" 
Claude suggested these fixes including the new safe_dump function to handle malformed EXIF tags written by some cameras.


Usage:
    python fix_timestamps.py <folder_path> "<YYYY-MM-DD HH:MM:SS>" [output_folder]
"""

import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import piexif

EXIF_FORMAT = "%Y:%m:%d %H:%M:%S"


def get_image_datetime(image_path):
    """Return the datetime stored in the image's EXIF data, or None if unavailable."""
    try:
        exif_dict = piexif.load(str(image_path))

        if piexif.ExifIFD.DateTimeOriginal in exif_dict["Exif"]:
            dt_str = exif_dict["Exif"][piexif.ExifIFD.DateTimeOriginal].decode("utf-8")
        elif piexif.ImageIFD.DateTime in exif_dict["0th"]:
            dt_str = exif_dict["0th"][piexif.ImageIFD.DateTime].decode("utf-8")
        else:
            return None

        return datetime.strptime(dt_str.strip("\x00 "), EXIF_FORMAT)

    except Exception as e:
        print(f"Error reading {image_path}: {e}")
        return None


def safe_dump(exif_dict):
    """
    Like piexif.dump, but tolerates malformed tags written by some cameras.

    If piexif complains that a tag has the wrong type (e.g. an integer where a
    fraction is expected), the tag is converted if possible, otherwise removed,
    and the dump is retried.
    """
    for _ in range(50):
        try:
            return piexif.dump(exif_dict)
        except ValueError as e:
            match = re.search(r"(\d+) in (\w+) IFD", str(e))
            if not match:
                raise
            tag, ifd = int(match.group(1)), match.group(2)
            value = exif_dict[ifd].get(tag)
            expected = piexif.TAGS.get(ifd, {}).get(tag, {}).get("type")

            if isinstance(value, int) and expected in (piexif.TYPES.Rational, piexif.TYPES.SRational):
                exif_dict[ifd][tag] = (value, 1)  # integer -> fraction
            else:
                exif_dict[ifd].pop(tag, None)  # drop the unfixable tag
    raise ValueError("Too many malformed EXIF tags to repair")


def set_image_datetime(source_path, new_datetime, output_path=None):
    """
    Write new_datetime into the image's EXIF data.

    The JPEG pixel data is NOT re-encoded; only the EXIF block is replaced,
    so there is no quality loss.

    Args:
        source_path: Image to read from.
        new_datetime: New datetime (datetime object).
        output_path: Where to write the result. None = modify source_path itself.
    """
    try:
        source_path = Path(source_path)
        output_path = Path(output_path) if output_path else source_path

        exif_dict = piexif.load(str(source_path))

        dt_bytes = new_datetime.strftime(EXIF_FORMAT).encode("utf-8")
        exif_dict["Exif"][piexif.ExifIFD.DateTimeOriginal] = dt_bytes
        exif_dict["Exif"][piexif.ExifIFD.DateTimeDigitized] = dt_bytes
        exif_dict["0th"][piexif.ImageIFD.DateTime] = dt_bytes

        exif_bytes = safe_dump(exif_dict)

        # Copy first (if writing elsewhere), then swap in the new EXIF block
        if output_path != source_path:
            shutil.copy2(source_path, output_path)
        piexif.insert(exif_bytes, str(output_path))

        return True

    except Exception as e:
        print(f"Error writing {source_path}: {e}")
        return False


def correct_timestamps(folder_path, correct_first_datetime, output_folder=None,
                       image_extensions=None, create_backup=True):
    """
    Correct timestamps for all images in a folder while preserving time intervals.

    The first image (alphabetically) is set to correct_first_datetime, and every
    other image is shifted by the same offset.
    """
    if image_extensions is None:
        image_extensions = [".jpg", ".jpeg"]
    image_extensions = {e.lower() for e in image_extensions}

    if isinstance(correct_first_datetime, str):
        correct_first_datetime = datetime.strptime(correct_first_datetime, "%Y-%m-%d %H:%M:%S")

    folder = Path(folder_path)
    if not folder.is_dir():
        print(f"Folder not found: {folder_path}")
        return

    # Case-insensitive match; avoids duplicates on Windows/macOS
    image_files = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in image_extensions
    )

    if not image_files:
        print(f"No images found in {folder_path}")
        return

    print(f"Found {len(image_files)} images")

    first_image = image_files[0]
    first_original_datetime = get_image_datetime(first_image)
    if first_original_datetime is None:
        print(f"Could not read timestamp from first image: {first_image}")
        return

    time_offset = correct_first_datetime - first_original_datetime

    print(f"\nFirst image: {first_image.name}")
    print(f"Original timestamp: {first_original_datetime}")
    print(f"Correct timestamp: {correct_first_datetime}")
    print(f"Time offset: {time_offset}")
    print("\nProcessing images...\n")

    if output_folder:
        Path(output_folder).mkdir(parents=True, exist_ok=True)

    success_count = 0
    for img_file in image_files:
        original_dt = get_image_datetime(img_file)
        if original_dt is None:
            print(f"- {img_file.name}: no timestamp, skipped")
            continue

        corrected_dt = original_dt + time_offset

        if output_folder:
            out_path = Path(output_folder) / img_file.name
        else:
            out_path = img_file  # modify in place
            if create_backup:
                backup_path = img_file.with_suffix(img_file.suffix + ".bak")
                # Never overwrite an existing backup (it holds the true original)
                if not backup_path.exists():
                    shutil.copy2(img_file, backup_path)

        if set_image_datetime(img_file, corrected_dt, out_path):
            print(f"✓ {img_file.name}: {original_dt} → {corrected_dt}")
            success_count += 1
        else:
            print(f"✗ {img_file.name}: Failed to update")

    print(f"\n{'=' * 60}")
    print(f"Successfully processed {success_count}/{len(image_files)} images")
    if output_folder:
        print(f"Corrected images saved to: {output_folder}")
    elif create_backup:
        print("Backup copies of the originals saved with a .bak extension")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print('Usage: python fix_timestamps.py <folder_path> "<YYYY-MM-DD HH:MM:SS>" [output_folder]')
        print('Example: python fix_timestamps.py ./images "2024-11-09 13:20:00" ./corrected')
        sys.exit(1)

    folder = sys.argv[1]
    correct_dt = sys.argv[2]
    output = sys.argv[3] if len(sys.argv) > 3 else None

    correct_timestamps(folder, correct_dt, output)