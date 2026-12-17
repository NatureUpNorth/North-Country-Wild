"""
Shared loading, parsing, and validation for the camera deployments Google Sheet.

Used by:
  - sync_deployments_google_sheet.py (sheet -> deployments table)
  - image_deployment_mapping.py (image name -> deployment_number)

The sheet's deployment_number is the source of truth for deployment_id.
"""

import re
from dataclasses import dataclass
from datetime import datetime, time
from typing import Dict, List, Optional, Tuple

import pandas as pd

import google_sheets

REQUIRED_COLUMNS = {"deployment_number", "cam_num", "sd_num", "deployment_date", "collection_date"}
DEPLOYMENT_NUMBER_PATTERN = re.compile(r"^C\d{4}$")
NUMERIC_COLUMNS = ["latitude", "longitude", "battery_percent_start", "battery_percent_end"]
BOOLEAN_COLUMNS = ["device_worked_at_collection"]


def load_deployments_sheet(source: Optional[str] = None) -> pd.DataFrame:
    """
    Load the camera deployments sheet. `source` may be a local .csv/.tsv path or URL;
    defaults to the published TSV of the deployments Google Sheet.
    """
    source = source or google_sheets.CAMERA_DEPLOYMENTS_TSV_URL
    if source.startswith("http"):
        handle = google_sheets.get_gsheet_as_byteslike(source)
        sep = "," if "output=csv" in source else "\t"
    else:
        handle = source
        sep = "," if source.lower().endswith(".csv") else "\t"
    df = pd.read_csv(handle, sep=sep, dtype=str)
    if "deployment_number" in df.columns:
        df["deployment_number"] = df["deployment_number"].str.strip()
    return df


def normalize_device_number(value) -> Optional[str]:
    """
    Normalize a camera or SD card number to the 3-character form used in filenames.

    Handles the free-form values in the sheet: "7" -> "007", "16-2" -> "162",
    "0A" / "A" -> "00A", "no number; used 999" -> "999", "0162" -> "162".
    Filename parts go through the same function so both sides compare equal.
    """
    if value is None or pd.isna(value):
        return None
    raw = str(value).strip()
    compact = raw.replace("-", "").replace(" ", "")
    if not re.fullmatch(r"[A-Za-z0-9]{1,5}", compact):
        numbers = re.findall(r"\d+", raw)
        if not numbers:
            return None
        compact = numbers[-1]
    return compact.upper().lstrip("0").zfill(3)


def camera_id(value) -> Optional[str]:
    number = normalize_device_number(value)
    return f"C{number}" if number else None


def sd_card_id(value) -> Optional[str]:
    number = normalize_device_number(value)
    return f"SD{number}" if number else None


def parse_sheet_date(value):
    if value is None or pd.isna(value):
        return None
    text = str(value).strip().replace("Sept", "Sep")
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_sheet_time(value) -> Optional[time]:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


@dataclass
class DeploymentWindow:
    deployment_number: str
    camera: str
    sd_card: str
    start: datetime
    end: Optional[datetime]  # None = not collected yet / missing collection date
    start_time_missing: bool
    end_time_missing: bool
    duplicate_deployment_number: bool
    sheet_row: int

    def contains(self, timestamp: datetime, tolerance=None) -> bool:
        from datetime import timedelta

        tolerance = tolerance or timedelta(0)
        if timestamp < self.start - tolerance:
            return False
        return self.end is None or timestamp <= self.end + tolerance

    def describe(self) -> str:
        end = self.end.isoformat(sep=" ") if self.end else "open (no collection date)"
        return f"{self.deployment_number} [{self.start.isoformat(sep=' ')} -> {end}]"


def sheet_row_number(index: int) -> int:
    """Row number as seen in Google Sheets (header is row 1)."""
    return int(index) + 2


def _window_from_row(index, row, duplicated: set) -> Optional[DeploymentWindow]:
    deployment_number = row.get("deployment_number")
    camera = normalize_device_number(row.get("cam_num"))
    sd_card = normalize_device_number(row.get("sd_num"))
    start_date = parse_sheet_date(row.get("deployment_date"))
    if pd.isna(deployment_number) or not camera or not sd_card or not start_date:
        return None

    start_time = parse_sheet_time(row.get("deployment_time"))
    end_date = parse_sheet_date(row.get("collection_date"))
    end_time = parse_sheet_time(row.get("collection_time"))
    return DeploymentWindow(
        deployment_number=str(deployment_number),
        camera=camera,
        sd_card=sd_card,
        start=datetime.combine(start_date, start_time or time(0, 0, 0)),
        end=datetime.combine(end_date, end_time or time(23, 59, 59)) if end_date else None,
        start_time_missing=start_time is None,
        end_time_missing=end_date is not None and end_time is None,
        duplicate_deployment_number=deployment_number in duplicated,
        sheet_row=sheet_row_number(index),
    )


def _duplicated_deployment_numbers(deployments_df: pd.DataFrame) -> set:
    counts = deployments_df["deployment_number"].dropna().value_counts()
    return set(counts[counts > 1].index)


def build_deployment_windows(
    deployments_df: pd.DataFrame, verbose: bool = True
) -> Dict[Tuple[str, str], List[DeploymentWindow]]:
    missing = REQUIRED_COLUMNS - set(deployments_df.columns)
    if missing:
        raise ValueError(f"Deployments sheet is missing columns: {sorted(missing)}")

    duplicated = _duplicated_deployment_numbers(deployments_df)
    if duplicated and verbose:
        print(
            "WARNING: these deployment_number values appear more than once in the "
            f"deployments sheet and should be fixed there: {sorted(duplicated)}"
        )

    windows: Dict[Tuple[str, str], List[DeploymentWindow]] = {}
    for index, row in deployments_df.iterrows():
        window = _window_from_row(index, row, duplicated)
        if window:
            windows.setdefault((window.camera, window.sd_card), []).append(window)
    return windows


def validate_deployments_sheet(deployments_df: pd.DataFrame) -> pd.DataFrame:
    """
    Scan the sheet for data problems. Returns one row per issue with columns:
      sheet_row, deployment_number, severity ("error" | "warning"), issue

    Errors make a row unsafe to load (bad/missing key, unparseable dates, impossible or
    overlapping windows). Warnings are worth fixing but don't block loading.
    Only identifiers and dates are reported (no names or notes).
    """
    missing = REQUIRED_COLUMNS - set(deployments_df.columns)
    if missing:
        raise ValueError(f"Deployments sheet is missing columns: {sorted(missing)}")

    issues = []

    def add(index, severity, issue):
        issues.append(
            {
                "sheet_row": sheet_row_number(index),
                "deployment_number": deployments_df.at[index, "deployment_number"],
                "severity": severity,
                "issue": issue,
            }
        )

    duplicated = _duplicated_deployment_numbers(deployments_df)

    for index, row in deployments_df.iterrows():
        number = row.get("deployment_number")
        if pd.isna(number) or not str(number).strip():
            add(index, "error", "missing deployment_number")
        else:
            if number in duplicated:
                other_rows = [
                    sheet_row_number(i)
                    for i in deployments_df.index[deployments_df["deployment_number"] == number]
                    if i != index
                ]
                add(index, "error", f"deployment_number not unique (also on sheet row(s) {other_rows})")
            if not DEPLOYMENT_NUMBER_PATTERN.match(str(number)):
                add(index, "warning", f"deployment_number '{number}' doesn't look like C####")

        for column, label in (("cam_num", "camera"), ("sd_num", "SD card")):
            value = row.get(column)
            normalized = normalize_device_number(value)
            if normalized is None:
                add(index, "error", f"unparseable {label} number '{value}'")
            elif not str(value).strip().isdigit():
                add(index, "warning", f"{label} number '{value}' interpreted as '{normalized}'")

        if "Cam_SD" in deployments_df.columns and not pd.isna(row.get("Cam_SD")):
            expected = f"{camera_id(row.get('cam_num'))}_{sd_card_id(row.get('sd_num'))}"
            if str(row.get("Cam_SD")).strip() != expected:
                add(index, "warning", f"Cam_SD '{row.get('Cam_SD')}' disagrees with cam_num/sd_num ({expected})")

        start_date = parse_sheet_date(row.get("deployment_date"))
        if start_date is None:
            add(index, "error", f"missing/unparseable deployment_date '{row.get('deployment_date')}'")

        end_date = parse_sheet_date(row.get("collection_date"))
        if end_date is None and not pd.isna(row.get("collection_date")):
            add(index, "error", f"unparseable collection_date '{row.get('collection_date')}'")
        elif end_date is None:
            add(index, "warning", "no collection_date (deployment still out?)")

        for column in ("deployment_time", "collection_time"):
            value = row.get(column)
            if not pd.isna(value) and parse_sheet_time(value) is None:
                add(index, "error", f"unparseable {column} '{value}'")

        if "last_use_date" in deployments_df.columns:
            value = row.get("last_use_date")
            if not pd.isna(value) and parse_sheet_date(value) is None:
                add(index, "error", f"unparseable last_use_date '{value}'")

        for column in NUMERIC_COLUMNS:
            value = row.get(column, None)
            if value is None or pd.isna(value) or not str(value).strip():
                continue
            number = pd.to_numeric(str(value).strip(), errors="coerce")
            if pd.isna(number):
                add(index, "error", f"{column} '{value}' is not a number")
            elif column.startswith("battery") and not 0 <= number <= 100:
                add(index, "warning", f"{column} {value} is outside 0-100")

        for column in BOOLEAN_COLUMNS:
            value = row.get(column, None)
            if value is not None and not pd.isna(value) and str(value).strip().upper() not in ("TRUE", "FALSE", ""):
                add(index, "error", f"{column} '{value}' is not TRUE/FALSE")

        window = _window_from_row(index, row, duplicated)
        if window and window.end and window.end < window.start:
            add(index, "error", f"collection is before deployment: {window.describe()}")

    # A camera + SD card can only be in one place at a time
    for (camera, sd_card), windows in build_deployment_windows(deployments_df, verbose=False).items():
        windows = sorted(windows, key=lambda w: w.start)
        for earlier, later in zip(windows, windows[1:]):
            if earlier.end is None or earlier.end > later.start:
                issue = (
                    f"C{camera}_SD{sd_card} deployment window overlaps another: "
                    f"{earlier.describe()} vs {later.describe()}"
                )
                add(earlier.sheet_row - 2, "error", issue)
                add(later.sheet_row - 2, "error", issue)

    return pd.DataFrame(issues, columns=["sheet_row", "deployment_number", "severity", "issue"])


def print_validation_report(issues: pd.DataFrame, show_warnings: bool = True) -> None:
    errors = issues[issues["severity"] == "error"]
    warnings = issues[issues["severity"] == "warning"]
    with pd.option_context("display.max_colwidth", 200, "display.width", 250):
        if not errors.empty:
            print(f"\nERRORS ({len(errors)}) on {errors['sheet_row'].nunique()} sheet row(s); these rows will NOT be loaded:")
            print(errors.sort_values("sheet_row").to_string(index=False))
        if show_warnings and not warnings.empty:
            print(f"\nWARNINGS ({len(warnings)}); these rows will still be loaded:")
            print(warnings.sort_values("sheet_row").to_string(index=False))
    if errors.empty:
        print("\nNo blocking errors found in the deployments sheet.")
