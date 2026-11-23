#!/usr/bin/env python3
# ^ This first line is called a "shebang". On Mac/Linux it tells the system
#   to run this file with Python 3 if you run it directly (./catalog_files.py).
#   Python itself ignores it because it starts with "#" (a comment).

"""
This text between triple quotes, placed at the very top of a file, is called a
"docstring". It describes what the whole file does. Python doesn't run it; it's
documentation for humans (and for tools that read it).

Recursively scan a directory and write a CSV with six columns:
    file_name, file_path, file_type, file_size (bytes),
    file_size_readable (e.g. 1.2 MB), last_modified (local time)

Usage:
    python3 catalog_files.py /path/to/scan -o /path/to/output/catalog.csv
"""

# ---------------------------------------------------------------------------
# IMPORTS
# ---------------------------------------------------------------------------
# Python comes with a "standard library": lots of ready-made code you can
# bring into your program with `import`. Nothing here needs to be installed.

import argparse    # Reads the arguments typed after the script name on the command line
import csv         # Reads and writes CSV (comma-separated values) files correctly
import mimetypes   # Guesses what kind of file something is from its name
import os          # Works with files, folders, and paths on your computer
import sys         # Gives access to system-level things, like the error output stream
from datetime import datetime  # Lets us turn a timestamp into a readable date.
                               # "from X import Y" brings in just one piece (Y) of module X.

# ---------------------------------------------------------------------------
# A LOOKUP TABLE (a "dictionary")
# ---------------------------------------------------------------------------
# A dictionary stores pairs of "key": value. Here, each key is a file
# extension and each value is the category we want to label that file with.
# Looking up EXTENSION_MAP[".pdf"] gives us "document".
#
# The name is in ALL_CAPS. That's a Python convention meaning "this is a
# constant: set it once and don't change it while the program runs."
#
# We check this table first because Python's built-in guesser (mimetypes)
# sometimes misses extensions like .md, or labels things in ways we don't
# want (for example, calling .py or .json files "application/..." instead of
# something like "code").

EXTENSION_MAP = {
    # code
    ".py": "code", ".js": "code", ".ts": "code", ".java": "code", ".c": "code",
    ".cpp": "code", ".h": "code", ".cs": "code", ".go": "code", ".rs": "code",
    ".rb": "code", ".php": "code", ".sh": "code", ".bat": "code", ".sql": "code",
    ".html": "code", ".htm": "code", ".css": "code", ".json": "code",
    ".xml": "code", ".yaml": "code", ".yml": "code",
    # plain text / markup
    ".txt": "text", ".md": "text", ".rst": "text", ".log": "text",
    ".csv": "text", ".tsv": "text", ".ini": "text", ".cfg": "text",
    # documents
    ".pdf": "document", ".doc": "document", ".docx": "document",
    ".odt": "document", ".rtf": "document", ".xls": "document",
    ".xlsx": "document", ".ods": "document", ".ppt": "document",
    ".pptx": "document", ".odp": "document", ".epub": "document",
    # archives
    ".zip": "archive", ".tar": "archive", ".gz": "archive", ".tgz": "archive",
    ".bz2": "archive", ".xz": "archive", ".7z": "archive", ".rar": "archive",
    # media that some systems don't register
    ".heic": "image", ".webp": "image", ".svg": "image",
    ".flac": "audio", ".opus": "audio", ".m4a": "audio",
    ".mkv": "video", ".webm": "video",
}


# ---------------------------------------------------------------------------
# FUNCTION 1: classify
# ---------------------------------------------------------------------------
# A function is a named, reusable block of code. You define it once with
# `def`, then "call" it whenever you need it.
#   - `filename` is a "parameter": a placeholder for the value we pass in.
#   - The triple-quoted line right under `def` is the function's docstring.

def classify(filename):
    """Return a broad file-type category for a file name."""

    # os.path.splitext("photo.JPG") splits a name into ("photo", ".JPG").
    # The [1] picks the second item (counting starts at 0 in Python), which is
    # the extension. .lower() makes it lowercase so ".JPG" and ".jpg" match.
    ext = os.path.splitext(filename)[1].lower()

    # `in` checks whether a key exists in the dictionary.
    if ext in EXTENSION_MAP:
        # `return` hands a value back to whoever called the function and
        # immediately ends the function, so the code below won't run.
        return EXTENSION_MAP[ext]

    # If we get here, the extension wasn't in our table, so ask Python to
    # guess. guess_type returns TWO values: a MIME type (like "image/png")
    # and an encoding. We only want the first one. Using `_` as the name for
    # the second value is a convention meaning "I don't need this one."
    mime, _ = mimetypes.guess_type(filename)

    # If the guess failed, `mime` is None, which counts as False in an `if`.
    if mime:
        # A MIME type looks like "image/png". split("/") breaks it into
        # ["image", "png"] and [0] takes the first part: "image".
        main = mime.split("/")[0]

        # A tuple (the values in parentheses) is like a list that can't be
        # changed. `main in (...)` is True if main matches any of them.
        if main in ("image", "audio", "video", "text"):
            return main
        if main == "font":
            return "font"

    # Nothing matched, so use a catch-all label.
    return "other"


# ---------------------------------------------------------------------------
# FUNCTION 2: human_size
# ---------------------------------------------------------------------------
# Turns a number of bytes (like 2500000) into friendly text (like "2.4 MB").

def human_size(num_bytes):
    """Format a byte count like '1.2 MB' (1024-based units)."""

    # float() converts the number to a decimal number so we can divide
    # it and keep the fractional part (e.g. 2.4 instead of 2).
    size = float(num_bytes)

    # A `for` loop repeats code once for each item in a sequence.
    # We try each unit in order, from smallest to largest.
    for unit in ("B", "KB", "MB", "GB", "TB"):

        # If the number is under 1024, it fits nicely in this unit.
        # `or unit == "TB"` is a safety net: TB is the biggest unit we
        # have, so if we reach it we must stop here no matter how big the
        # number is.
        if size < 1024 or unit == "TB":

            # Two things to learn in this one line:
            #  1. f-strings: a string starting with f"..." lets you put
            #     variables inside curly braces {} and Python fills them in.
            #  2. A "conditional expression": `A if condition else B` picks A
            #     when the condition is true, otherwise B.
            # For plain bytes we show a whole number ("6 B"). For everything
            # else we show one decimal place; ":.1f" means "1 digit after
            # the decimal point" (e.g. "2.4 MB").
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"

        # Not small enough yet, so move up to the next unit. 1 KB is 1024
        # bytes, so dividing by 1024 converts to the next unit.
        # `size /= 1024` is shorthand for `size = size / 1024`.
        size /= 1024


# ---------------------------------------------------------------------------
# FUNCTION 3: build_catalog
# ---------------------------------------------------------------------------
# This is the heart of the program. It walks through every folder and
# collects information about every file.
#
# `skip_path=None` is a parameter with a "default value": if the caller
# doesn't supply one, it will be None (Python's way of saying "nothing").

def build_catalog(root_dir, skip_path=None):
    """Yield (name, path, type, size, readable size, modified) for every file under root_dir."""

    # You can define a function inside another function. This small one only
    # gets used by os.walk below, which calls it if it hits a problem such
    # as a folder you don't have permission to open.
    def on_error(err):
        # `file=sys.stderr` prints to the "error" stream instead of the
        # normal output. That keeps warnings separate from regular messages.
        print(f"Warning: could not access {err.filename}: {err.strerror}",
              file=sys.stderr)

    # os.walk() visits a folder, then each subfolder, then their subfolders,
    # and so on. At every folder it gives us three things, which we unpack
    # into three variables in one step:
    #   current -> the path of the folder we're in right now
    #   dirs    -> a list of the subfolder names inside it
    #   files   -> a list of the file names inside it
    # `onerror=on_error` passes our function in, to be called if there's a problem.
    for current, dirs, files in os.walk(root_dir, onerror=on_error):

        # Sorting `dirs` IN PLACE has a neat side effect: os.walk visits
        # subfolders in the order of this list, so the output comes out in
        # a predictable alphabetical order every time.
        dirs.sort()

        # sorted(files) gives us a new alphabetized list of this folder's files.
        # This inner loop runs once per file.
        for name in sorted(files):

            # os.path.join glues folder and file name together using the
            # right separator for your system ("/" on Mac/Linux, "\" on
            # Windows), which is safer than adding the strings yourself.
            full_path = os.path.join(current, name)

            # If the CSV we're writing is inside the folder we're scanning, we
            # don't want it to list itself. os.path.abspath turns a path into
            # its complete form so the two can be compared fairly.
            # `skip_path and ...` means: only do the comparison if skip_path
            # was actually given (None counts as False).
            if skip_path and os.path.abspath(full_path) == skip_path:
                # `continue` skips the rest of this loop pass and jumps
                # straight to the next file.
                continue

            # try/except lets us handle errors gracefully. Python runs the
            # code under `try`. If something goes wrong (like a broken
            # shortcut to a file that no longer exists), instead of crashing
            # it jumps to the `except` block.
            try:
                # os.stat() asks the operating system for facts about a
                # file: size, modification time, and more.
                info = os.stat(full_path)

                size = info.st_size               # size in bytes
                readable = human_size(size)       # e.g. "2.4 MB" (our function above)

                # st_mtime is the "last modified" time as a timestamp
                # (seconds since Jan 1, 1970). fromtimestamp converts it to a
                # date object, and strftime formats that date as text:
                #   %Y = 4-digit year, %m = month, %d = day,
                #   %H = hour (24h),   %M = minute, %S = second
                modified = datetime.fromtimestamp(info.st_mtime).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            except OSError as err:
                # OSError is the kind of error Python raises for file-system
                # problems. `as err` lets us look at the error details.
                print(f"Warning: could not read info for {full_path}: {err.strerror}",
                      file=sys.stderr)

                # Chained assignment: sets all three variables to an empty
                # string, so those CSV cells are just left blank.
                size = readable = modified = ""

            # `yield` is like `return`, but it doesn't end the function.
            # It hands back one row, then pauses right here. When the caller
            # asks for the next row, the function resumes where it left off.
            # A function that uses yield is called a "generator". It's
            # memory-friendly because rows are produced one at a time
            # instead of building one giant list of every file first.
            yield name, full_path, classify(name), size, readable, modified


# ---------------------------------------------------------------------------
# FUNCTION 4: main
# ---------------------------------------------------------------------------
# By convention, the code that ties everything together goes in `main()`.

def main():
    # argparse reads what you typed after the script name. We describe the
    # arguments we expect, and argparse handles the rest, including
    # generating a helpful message if you run the script with -h or --help.
    parser = argparse.ArgumentParser(
        description="Recursively list files in a directory to a CSV "
                    "(file_name, file_path, file_type, file_size, file_size_readable, last_modified)."
    )

    # A "positional" argument: you just type it, in order, after the script
    # name (the folder to scan). It's required automatically.
    parser.add_argument("directory", help="Directory to scan recursively")

    # An "option" argument: you give it a flag (-o, or the longer --output)
    # followed by a value. `required=True` means the script won't run without it.
    parser.add_argument(
        "-o", "--output", required=True,
        help="Full path of the CSV to create, e.g. /home/me/reports/files.csv"
    )

    # parse_args() reads the real command line and returns an object holding
    # the values. We can read them as args.directory and args.output.
    args = parser.parse_args()

    # Convert whatever the user typed (which might be relative, like ".")
    # into a full absolute path, so that results are consistent.
    root_dir = os.path.abspath(args.directory)

    # Make sure the folder actually exists and is a directory.
    # `not` flips True to False and vice versa.
    if not os.path.isdir(root_dir):
        # parser.error prints a message and exits the program cleanly.
        parser.error(f"'{args.directory}' is not a directory")

    output = args.output

    # If the output name has no extension at all, add ".csv". splitext gives
    # ("name", "") when there's no extension, and an empty string counts as
    # False, so `not ""` is True. `+=` adds onto the end of the string.
    if not os.path.splitext(output)[1]:
        output += ".csv"
    output = os.path.abspath(output)

    # Make sure the folder we're saving into exists. os.path.dirname gives us
    # just the folder part of the path. makedirs creates it (and any missing
    # parent folders). `exist_ok=True` means "no error if it's already there."
    out_dir = os.path.dirname(output)
    os.makedirs(out_dir, exist_ok=True)

    # A counter so we can report how many files we found.
    count = 0

    # `with open(...) as f:` opens a file and guarantees it gets closed
    # properly when the indented block ends, even if an error happens.
    #   "w"            -> open for writing (replaces the file if it exists)
    #   newline=""     -> needed so the csv module controls line endings itself
    #   encoding=utf-8 -> handles accented and non-English characters in names
    with open(output, "w", newline="", encoding="utf-8") as f:

        # The csv writer takes care of details such as putting quotes around
        # file names that contain commas.
        writer = csv.writer(f)

        # Write the header row first. A list is written as one CSV row.
        writer.writerow(["file_name", "file_path", "file_type", "file_size",
                         "file_size_readable", "last_modified"])

        # build_catalog is a generator, so this loop receives one row at a
        # time, each being a tuple of six values. We write each to the CSV
        # and add one to our counter.
        for row in build_catalog(root_dir, skip_path=output):
            writer.writerow(row)
            count += 1

    # Once the `with` block ends, the file is closed. Tell the user what happened.
    print(f"Wrote {count} entries to {output}")


# ---------------------------------------------------------------------------
# THE ENTRY POINT
# ---------------------------------------------------------------------------
# Every Python file has a built-in variable called __name__. When you run a
# file directly (python3 catalog_files.py ...), __name__ is set to "__main__".
# When the file is instead imported by another program, it's set to the
# module's name. So this check means: "only run main() if this file was run
# directly, not if it was just imported." Without it, importing this file
# would immediately start scanning folders.

if __name__ == "__main__":
    main()
