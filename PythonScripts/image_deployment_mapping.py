"""
Connect standardized image names to a deployment_number from the camera deployments
Google Sheet.

Images are renamed on ingest to C{cam}_SD{sd}_{YYYYMMDDHHmmss}_{original}. A given
camera + SD card combination can only be in one place during one deployment window
(deployment date/time -> collection date/time), so we match each image to the sheet row
whose camera, SD card, and window contain the image's timestamp.

This module is used two ways:
  1. Imported by upload_and_process_images.py, which maps images at the moment they get
     their final standardized name.
  2. As a standalone CLI to backfill mappings for images that were already renamed, e.g.

     python image_deployment_mapping.py --path-to-images /path/to/Processed
     python image_deployment_mapping.py --image-list-csv my-bucket_image_inventory.csv

Output is a CSV (upserted on image_name), and optionally the `images` table in the
relational database (--write-to-database).

match_status values:
  matched                       timestamp falls inside exactly one deployment window
  matched_within_tolerance      no exact window, but exactly one window within the tolerance
  ambiguous                     more than one window contains the timestamp
  duplicate_deployment_number   matched a row whose deployment_number is reused in the sheet
  no_deployment_for_camera_sd   camera/SD combination not in the sheet at all
  no_matching_window            camera/SD in the sheet, but no window contains the timestamp
  no_exif_timestamp             image had no EXIF DateTimeOriginal (name uses processing time)
  unparseable_filename          name doesn't follow C{cam}_SD{sd}_{timestamp}_ convention
"""

import argparse
import os
import re
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

from deployments_sheet import (
    DeploymentWindow,
    build_deployment_windows,
    load_deployments_sheet,
    normalize_device_number,
)

DEFAULT_MAP_PATH = "image_deployment_map.csv"
DEFAULT_TOLERANCE_HOURS = 24.0
MATCHED_STATUSES = {"matched", "matched_within_tolerance"}

MAP_COLUMNS = [
    "image_name",
    "camera_id",
    "sd_card_id",
    "image_timestamp",
    "deployment_number",
    "match_status",
    "match_note",
    "mapped_at",
]

_FILENAME_PATTERN = re.compile(
    r"^C(?P<cam>[A-Za-z0-9]+)_SD(?P<sd>[A-Za-z0-9]+)_(?P<ts>\d{14})_"
)


def parse_image_name(image_name: str) -> Optional[Tuple[str, str, datetime]]:
    match = _FILENAME_PATTERN.match(os.path.basename(image_name))
    if not match:
        return None
    try:
        timestamp = datetime.strptime(match.group("ts"), "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return (
        normalize_device_number(match.group("cam")),
        normalize_device_number(match.group("sd")),
        timestamp,
    )


def match_timestamp_to_deployment(
    camera: str,
    sd_card: str,
    timestamp: datetime,
    windows: Dict[Tuple[str, str], List[DeploymentWindow]],
    tolerance_hours: float = DEFAULT_TOLERANCE_HOURS,
) -> Tuple[Optional[str], str, str]:
    """Returns (deployment_number, match_status, match_note)."""
    candidates = windows.get((camera, sd_card), [])
    if not candidates:
        return None, "no_deployment_for_camera_sd", f"no sheet rows for C{camera}_SD{sd_card}"

    status = "matched"
    hits = [w for w in candidates if w.contains(timestamp)]
    if not hits and tolerance_hours:
        hits = [w for w in candidates if w.contains(timestamp, timedelta(hours=tolerance_hours))]
        status = "matched_within_tolerance"

    if not hits:
        options = "; ".join(w.describe() for w in candidates)
        return None, "no_matching_window", f"windows for this camera/SD: {options}"
    if len(hits) > 1:
        options = "; ".join(w.describe() for w in hits)
        return None, "ambiguous", f"timestamp fits multiple deployments: {options}"

    window = hits[0]
    notes = []
    if status == "matched_within_tolerance":
        notes.append(f"outside recorded window {window.describe()}")
    if window.end is None:
        notes.append("collection date missing in sheet")
    if window.start_time_missing or window.end_time_missing:
        notes.append("deployment/collection time missing in sheet; used whole day")
    if window.duplicate_deployment_number:
        status = "duplicate_deployment_number"
        notes.append("deployment_number is reused in the sheet; fix before trusting")
    return window.deployment_number, status, "; ".join(notes)


def build_image_deployment_map(
    image_names: Iterable[str],
    deployments_df: Optional[pd.DataFrame] = None,
    tolerance_hours: float = DEFAULT_TOLERANCE_HOURS,
    images_without_exif_timestamp: Optional[set] = None,
) -> pd.DataFrame:
    """
    Map each standardized image name to a deployment_number.

    images_without_exif_timestamp: names whose timestamp came from the processing
    clock instead of EXIF; these are never matched, since the timestamp is meaningless.
    """
    if deployments_df is None:
        deployments_df = load_deployments_sheet()
    windows = build_deployment_windows(deployments_df)
    no_exif = images_without_exif_timestamp or set()
    mapped_at = datetime.now().isoformat(timespec="seconds")

    records = []
    for image_name in image_names:
        image_name = os.path.basename(image_name)
        record = dict.fromkeys(MAP_COLUMNS)
        record.update(image_name=image_name, mapped_at=mapped_at)
        parsed = parse_image_name(image_name)
        if parsed is None:
            record.update(match_status="unparseable_filename", match_note="")
            records.append(record)
            continue

        camera, sd_card, timestamp = parsed
        record.update(
            camera_id=f"C{camera}",
            sd_card_id=f"SD{sd_card}",
            image_timestamp=timestamp.isoformat(sep=" "),
        )
        if image_name in no_exif:
            record.update(
                match_status="no_exif_timestamp",
                match_note="timestamp in name is processing time, not capture time",
            )
        else:
            deployment_number, status, note = match_timestamp_to_deployment(
                camera, sd_card, timestamp, windows, tolerance_hours
            )
            record.update(
                deployment_number=deployment_number, match_status=status, match_note=note
            )
        records.append(record)
    return pd.DataFrame(records, columns=MAP_COLUMNS)


def summarize_mapping(mapping_df: pd.DataFrame) -> None:
    if mapping_df.empty:
        print("No images to map.")
        return
    print("\nImage -> deployment mapping summary:")
    summary = (
        mapping_df.fillna({"deployment_number": "(none)"})
        .groupby(["camera_id", "sd_card_id", "deployment_number", "match_status"], dropna=False)
        .size()
        .rename("images")
        .reset_index()
    )
    print(summary.to_string(index=False))
    unmatched = mapping_df[~mapping_df["match_status"].isin(MATCHED_STATUSES)]
    if not unmatched.empty:
        print(
            f"\nWARNING: {len(unmatched)} of {len(mapping_df)} image(s) were not cleanly "
            "matched. Check match_status/match_note in the output file. Example note: "
            f"{unmatched['match_note'].iloc[0]}"
        )
    n_deployments = mapping_df["deployment_number"].dropna().nunique()
    if n_deployments > 1:
        print(
            f"\nNOTE: these images span {n_deployments} deployments. That's expected for "
            "a backfill, but unusual for a single SD card."
        )


def write_mapping_csv(mapping_df: pd.DataFrame, path: str = DEFAULT_MAP_PATH) -> None:
    """Upsert rows into the mapping CSV, keyed on image_name (newest mapping wins)."""
    if os.path.exists(path):
        existing = pd.read_csv(path, dtype=str)
        mapping_df = pd.concat([existing, mapping_df.astype(str).replace("None", "")])
    mapping_df = mapping_df.drop_duplicates(subset="image_name", keep="last")
    mapping_df.sort_values("image_name").to_csv(path, index=False, columns=MAP_COLUMNS)
    print(f"Wrote image -> deployment mapping to {os.path.abspath(path)}")


def write_mapping_to_database(
    mapping_df: pd.DataFrame, environment: str = "north_country_wild"
) -> None:
    """
    Upsert into the `images` table. Leaves capture_event_id alone on conflict so a
    re-run doesn't wipe it. deployment_id is only set for cleanly matched images.

    Requirements: the referenced sd_cards rows must exist (images.sd_card_id FK), and
    deployments.deployment_id must hold the sheet's deployment_number for joins to work.
    """
    # Imported lazily so the CSV path works without psycopg2/database access
    import database_helpers
    from psycopg2.extras import execute_values

    parsed = mapping_df[mapping_df["image_timestamp"].notna()]
    rows = [
        (
            r.image_name,
            r.camera_id,
            r.sd_card_id,
            r.deployment_number if r.match_status in MATCHED_STATUSES else None,
            r.image_timestamp,
        )
        for r in parsed.itertuples()
    ]
    if not rows:
        print("No images with parseable names to write to the database.")
        return

    sql = """
        INSERT INTO images (image_id, camera_id, sd_card_id, deployment_id, "timestamp")
        VALUES %s
        ON CONFLICT (image_id) DO UPDATE SET
            camera_id = EXCLUDED.camera_id,
            sd_card_id = EXCLUDED.sd_card_id,
            deployment_id = EXCLUDED.deployment_id,
            "timestamp" = EXCLUDED."timestamp"
    """
    conn = database_helpers.get_connection(environment)
    try:
        with conn.cursor() as cursor:
            execute_values(cursor, sql, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        database_helpers.return_connection(environment, conn)
    print(f"Upserted {len(rows)} row(s) into the images table.")


def map_and_record(
    image_names: Iterable[str],
    output_csv: str = DEFAULT_MAP_PATH,
    deployments_source: Optional[str] = None,
    tolerance_hours: float = DEFAULT_TOLERANCE_HOURS,
    write_to_database: bool = False,
    images_without_exif_timestamp: Optional[set] = None,
) -> Optional[pd.DataFrame]:
    """
    Entry point for processing scripts. Never raises: a mapping failure (e.g. no network
    to fetch the sheet) shouldn't abort image processing; it can be backfilled later.
    """
    image_names = list(image_names)
    try:
        deployments_df = load_deployments_sheet(deployments_source)
        mapping_df = build_image_deployment_map(
            image_names, deployments_df, tolerance_hours, images_without_exif_timestamp
        )
        summarize_mapping(mapping_df)
        write_mapping_csv(mapping_df, output_csv)
    except Exception as e:
        print(
            f"\nWARNING: could not map {len(image_names)} image(s) to deployments: {e}\n"
            "Image processing will continue. Backfill later with:\n"
            "  python image_deployment_mapping.py --path-to-images <processed folder>"
        )
        return None

    if write_to_database:
        try:
            write_mapping_to_database(mapping_df)
        except Exception as e:
            print(f"\nWARNING: database write failed ({e}); the CSV mapping was still written.")
    return mapping_df


def add_mapping_args(parser: argparse.ArgumentParser) -> None:
    """Shared CLI options, also used by upload_and_process_images.py subcommands."""
    parser.add_argument(
        "--image-deployment-map-path",
        type=str,
        default=DEFAULT_MAP_PATH,
        help=f"CSV to upsert image -> deployment_number mappings into (default: ./{DEFAULT_MAP_PATH})",
    )
    parser.add_argument(
        "--deployments-source",
        type=str,
        default=None,
        help="local .csv/.tsv export or URL of the deployments sheet; defaults to the published Google Sheet",
    )
    parser.add_argument(
        "--tolerance-hours",
        type=float,
        default=DEFAULT_TOLERANCE_HOURS,
        help="if an image falls outside every recorded window, accept a unique window within this many hours (0 disables)",
    )
    parser.add_argument(
        "--write-to-database",
        action="store_true",
        default=False,
        help="also upsert mappings into the images table (requires database access)",
    )


def _list_images_in_directory(path: str) -> List[str]:
    return sorted(
        name
        for name in os.listdir(path)
        if not name.startswith(".") and os.path.isfile(os.path.join(path, name))
    )


def get_args():
    parser = argparse.ArgumentParser(
        description="Backfill image -> deployment_number mappings for already-renamed images"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--path-to-images", type=str, help="folder of renamed images")
    source.add_argument(
        "--image-list-csv",
        type=str,
        help="CSV with a `filename` column, e.g. output of list_image_bucket_contents.py",
    )
    add_mapping_args(parser)
    return parser.parse_args()


if __name__ == "__main__":
    args = get_args()
    if args.path_to_images:
        names = _list_images_in_directory(args.path_to_images)
    else:
        names = pd.read_csv(args.image_list_csv, dtype=str)["filename"].dropna().tolist()
    map_and_record(
        names,
        output_csv=args.image_deployment_map_path,
        deployments_source=args.deployments_source,
        tolerance_hours=args.tolerance_hours,
        write_to_database=args.write_to_database,
    )
