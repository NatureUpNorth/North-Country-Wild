"""
This script pulls the data from the deployment google sheet (a resource where researchers and students
can manually enter metadata information regarding camera trap deployments), cleans up
the data, and upserts (i.e.) updates the "deployments" table in the relational database

The sheet's deployment_number is the source of truth for deployment_id.

Before loading, the sheet is scanned for data problems (non-unique or missing
deployment_number, unparseable camera/SD numbers or dates, collection before deployment,
overlapping windows for the same camera + SD card, ...). Rows with errors are printed and
NOT loaded; fix them in the Google Sheet and re-run. Warnings are printed but still loaded.

Note: This script is a work-in-progress and may need modifications before use.

Usage:
If you're in the same repo as the script, run:

python (or python3) sync_deployments_google_sheet.py --dry-run   # scan only, no database
python (or python3) sync_deployments_google_sheet.py             # scan, then upsert clean rows

Future work: We need to adapt this for different device types and map open-form strings
to standardized ID values (e.g. mapping protocol to protocol_id)
"""

import argparse
from datetime import datetime, time

import pandas as pd

import deployments_sheet

TABLE_NAME_TO_UPSERT_INTO = "deployments"
COLUMNS = [
    "deployment_id",
    "deployer_names",
    "latitude",
    "longitude",
    "site",
    "protocol",
    "protocol_id",
    "deployment_date",
    "deployment_time",
    "collection_date",
    "collection_time",
    "last_use_date",
    "device_type",
    "device_id",
    "sd_card_id",
    "media_type",
    "battery_percent_start",
    "battery_percent_end",
    "device_worked_at_collection",
    "tree_species",
    "tree_species_id",
    "deployment_notes",
    "flag",
    "flag_notes",
]


def _iso_date(value):
    parsed = deployments_sheet.parse_sheet_date(value)
    return parsed.isoformat() if parsed else None


def _combined_timestamp(date_value, time_value):
    """Date + time as an ISO timestamp, or None if either is missing."""
    parsed_date = deployments_sheet.parse_sheet_date(date_value)
    parsed_time = deployments_sheet.parse_sheet_time(time_value)
    if parsed_date is None or parsed_time is None:
        return None
    return datetime.combine(parsed_date, parsed_time).isoformat(sep=" ")


def _strip_text(df: pd.DataFrame) -> pd.DataFrame:
    """Trim stray whitespace (e.g. 'Browning ', 'Grasse River Corridor ') and blank -> NULL."""
    df = df.copy()
    for column in df.columns:
        if df[column].dtype == object:
            stripped = df[column].str.strip()
            df[column] = stripped.mask(stripped == "")
    return df


def build_deployments_table(sheet_df: pd.DataFrame) -> pd.DataFrame:
    df = _strip_text(sheet_df).rename(
        columns={
            "camera_trappers": "deployer_names",
            "forest_or_site_name": "site",
            "FLAG": "flag",
            "FLAG_comments": "flag_notes",
        }
    )
    df["deployment_id"] = df["deployment_number"]
    df["device_id"] = df["cam_num"].apply(deployments_sheet.camera_id)
    df["sd_card_id"] = df["sd_num"].apply(deployments_sheet.sd_card_id)
    # The camera deployments google sheet is separate from audiomoth deployment google sheet
    # We'll eventually want to do this same excercise, plugging in audio google sheet
    # and set value here to audio
    df["device_type"] = "camera"

    df["deployment_time"] = [
        _combined_timestamp(d, t) for d, t in zip(df["deployment_date"], df["deployment_time"])
    ]
    df["collection_time"] = [
        _combined_timestamp(d, t) for d, t in zip(df["collection_date"], df["collection_time"])
    ]
    for column in ("deployment_date", "collection_date", "last_use_date"):
        df[column] = df[column].apply(_iso_date)
    for column in deployments_sheet.NUMERIC_COLUMNS:
        df[column] = pd.to_numeric(df[column])
    df["device_worked_at_collection"] = df["device_worked_at_collection"].str.upper()

    # Future addition: need to map protocol_id on protocol, right now it's free-form text
    # but we eventually want to standardize how text transaltes to ID
    # E.g., "Snapshot", "snapshot", and "SNAPSHOT" should all map to same ID
    # need to map tree_species_id on tree_species
    df["protocol_id"] = None
    df["tree_species_id"] = None
    return df[COLUMNS]


def build_devices_table(sheet_df: pd.DataFrame) -> pd.DataFrame:
    """
    One row per camera. Brand/model spelling varies across sheet rows, so use the most
    recent non-blank value. Only used to seed new devices; existing rows aren't changed.
    """
    df = _strip_text(sheet_df)
    df["device_id"] = df["cam_num"].apply(deployments_sheet.camera_id)
    df["_date"] = df["deployment_date"].apply(deployments_sheet.parse_sheet_date)
    df = df.dropna(subset=["device_id"]).sort_values("_date", na_position="first")
    devices = df.groupby("device_id").agg(
        brand=("camera_brand", "last"), model=("camera_model", "last")
    )
    return devices.reset_index()[["device_id", "brand", "model"]]


def build_sd_cards_table(deployments_df: pd.DataFrame) -> pd.DataFrame:
    """One row per SD card ID; model/transfer_rate/memory_capacity left NULL for now."""
    sd_cards = pd.DataFrame({"sd_card_id": sorted(deployments_df["sd_card_id"].dropna().unique())})
    for column in ("model", "transfer_rate", "memory_capacity"):
        sd_cards[column] = None
    return sd_cards


def get_args():
    parser = argparse.ArgumentParser(
        description="Validate the camera deployments Google Sheet and upsert clean rows into the deployments table"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="only scan the sheet and report problems; don't touch the database",
    )
    parser.add_argument(
        "--deployments-source",
        type=str,
        default=None,
        help="local .csv/.tsv export or URL of the deployments sheet; defaults to the published Google Sheet",
    )
    parser.add_argument(
        "--issues-csv",
        type=str,
        default=None,
        help="optionally write every error/warning found to this CSV",
    )
    parser.add_argument(
        "--hide-warnings",
        action="store_true",
        default=False,
        help="only print errors, not warnings",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = get_args()
    print("Scanning camera deployment google sheet")
    sheet_df = deployments_sheet.load_deployments_sheet(args.deployments_source)

    issues = deployments_sheet.validate_deployments_sheet(sheet_df)
    deployments_sheet.print_validation_report(issues, show_warnings=not args.hide_warnings)
    if args.issues_csv:
        issues.sort_values("sheet_row").to_csv(args.issues_csv, index=False)
        print(f"Wrote issues to {args.issues_csv}")

    error_rows = set(issues.loc[issues["severity"] == "error", "sheet_row"])
    clean_sheet_df = sheet_df[
        [deployments_sheet.sheet_row_number(i) not in error_rows for i in sheet_df.index]
    ]
    upsert_df = build_deployments_table(clean_sheet_df)
    devices_df = build_devices_table(clean_sheet_df)
    sd_cards_df = build_sd_cards_table(upsert_df)
    print(
        f"\n{len(upsert_df)} of {len(sheet_df)} sheet rows are clean enough to load "
        f"({len(sheet_df) - len(upsert_df)} excluded)."
    )

    if args.dry_run:
        print("Dry run: database not updated.")
    else:
        # Imported here so --dry-run works without psycopg2/database access
        import database_helpers

        # devices and sd_cards must exist before deployments (foreign keys).
        # Insert new IDs only, so hand-curated rows are never overwritten.
        print(f"Seeding any new devices ({len(devices_df)} cameras in sheet)")
        database_helpers.upsert_from_df(
            devices_df, "devices", pkeys=["device_id"],
            use_custom_na_rep=True, do_nothing_on_conflict=True,
        )
        print(f"Seeding any new sd_cards ({len(sd_cards_df)} SD cards in sheet)")
        database_helpers.upsert_from_df(
            sd_cards_df, "sd_cards", pkeys=["sd_card_id"],
            use_custom_na_rep=True, do_nothing_on_conflict=True,
        )
        print(f"Upserting {len(upsert_df)} rows into {TABLE_NAME_TO_UPSERT_INTO}")
        database_helpers.upsert_from_df(
            upsert_df,
            TABLE_NAME_TO_UPSERT_INTO,
            pkeys=["deployment_id"],
            use_custom_na_rep=True,
        )
