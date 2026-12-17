"""
Parse a Zooniverse classification export (CSV) and load any new classifications into
the database:

  zooniverse_subjects             one row per subject (ID only)
  zooniverse_classifications      one row per volunteer submission (annotations parsed into zooniverse_annotations; re-download the export to re-parse)
  zooniverse_annotations          parsed: one row per species choice / question answer

Run this manually after downloading a fresh export from the Zooniverse project's
Data Exports page ("Request new classification export"). Zooniverse classifications are
immutable, so only classification_ids not already in the database are loaded; re-running
on the same or a newer export is safe.

Volunteer names, IP addresses, and the `expert` username are never read into memory.
Only the pseudonymous numeric Zooniverse user_id is kept.

Usage:
    # Parse and summarize only (no database); optionally write parsed CSVs to inspect
    python sync_zooniverse_classifications.py --classifications-csv export.csv --dry-run \\
        [--output-dir parsed_zooniverse]

    # Load new classifications into the database
    python sync_zooniverse_classifications.py --classifications-csv export.csv
"""

import argparse
import json
import os
import re
from typing import Any, Dict, List, Optional

import pandas as pd

ENVIRONMENT = "north_country_wild"

# Columns read from the export. user_name and user_ip are deliberately excluded.
EXPORT_COLUMNS = [
    "classification_id",
    "user_id",
    "workflow_id",
    "workflow_name",
    "workflow_version",
    "created_at",
    "gold_standard",
    "expert",
    "metadata",
    "annotations",
    "subject_data",
    "subject_ids",
]

_IMAGE_KEY = re.compile(r"^image_?(\d+)$", re.IGNORECASE)

# "Is there an animal?" answers across workflow versions -> normalized presence value
_PRESENCE_ANSWERS = [
    (re.compile(r"^yes, i see at least one human", re.I), "yes_human"),
    (re.compile(r"^yes, i see at least one animal", re.I), "yes_animal"),
    (re.compile(r"^yes$", re.I), None),  # depends on question wording, see below
    (re.compile(r"^(no\b|i don't think so)", re.I), "no"),
    (re.compile(r"^i'?m not sure", re.I), "unsure"),
]


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _yes_no(value) -> Optional[bool]:
    if isinstance(value, str):
        if value.strip().upper() == "YES":
            return True
        if value.strip().upper() == "NO":
            return False
    return None


def _first_matching(answers: Dict[str, Any], predicate) -> Any:
    for key, value in answers.items():
        if predicate(key.upper()):
            return value
    return None


def normalize_presence(answer: Optional[str], task_label: Optional[str]) -> Optional[str]:
    if not isinstance(answer, str) or not answer.strip():
        return None
    text = answer.strip()
    for pattern, normalized in _PRESENCE_ANSWERS:
        if pattern.match(text):
            if normalized is None:  # plain "Yes"
                asks_about_humans = bool(task_label) and "human" in task_label.lower()
                return "yes_any" if asks_about_humans else "yes_animal"
            return normalized
    return None


def _is_presence_question(task_label: Optional[str], answer: Any) -> bool:
    if task_label:
        return bool(re.search(r"is there an? .*animal", task_label, re.I))
    return normalize_presence(answer, None) is not None


def parse_annotations(classification_id: int, raw: str) -> List[Dict[str, Any]]:
    """One row per survey species choice, or per single-value answer."""
    rows = []
    index = 0
    for task in json.loads(raw):
        task_id = task.get("task")
        task_label = task.get("task_label")
        value = task.get("value")
        if isinstance(value, list) and not value:
            # Survey submitted with no species selected; keep it as a vote with no choice
            rows.append({
                "classification_id": classification_id,
                "annotation_index": index,
                "task_id": task_id,
                "task_type": "survey",
            })
            index += 1
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            row = {
                "classification_id": classification_id,
                "annotation_index": index,
                "task_id": task_id,
            }
            if isinstance(item, dict) and "choice" in item:
                answers = item.get("answers") or {}
                behaviors = _first_matching(answers, lambda k: "BEHAVIOR" in k)
                if isinstance(behaviors, str):
                    behaviors = [behaviors]
                row.update(
                    task_type="survey",
                    choice=item.get("choice"),
                    how_many=_first_matching(answers, lambda k: k.startswith("HOWMANY")),
                    behaviors=behaviors or None,
                    young_present=_yes_no(answers.get("YOUNGPRESENT")),
                    antlers_present=_yes_no(answers.get("ANTLERSPRESENT")),
                    snow_depth=_first_matching(answers, lambda k: "SNOWDEPTH" in k),
                    precipitation=_yes_no(
                        _first_matching(answers, lambda k: "RAINING" in k or "PRECIPITATION" in k)
                    ),
                    answers=answers or None,
                )
            else:
                answer_text = item if isinstance(item, str) else (
                    None if item is None else json.dumps(item)
                )
                row.update(
                    task_type="answer",
                    answer_text=answer_text,
                    presence=normalize_presence(answer_text, task_label)
                    if _is_presence_question(task_label, answer_text)
                    else None,
                )
            rows.append(row)
            index += 1
    return rows


def _parse_subject_data(raw: str) -> Dict[str, Any]:
    data = json.loads(raw)
    subject_id, fields = next(iter(data.items()))
    fields = dict(fields or {})
    fields.pop("retired", None)  # retirement status isn't stored
    filenames = {}
    for key in list(fields):
        match = _IMAGE_KEY.match(key)
        if match:
            filenames[int(match.group(1))] = fields.pop(key) or None
    if not filenames and fields.get("image_name"):
        filenames[1] = fields.pop("image_name")
    return {
        "subject_id": int(subject_id),
        # [(frame, filename), ...] in frame order; any number of images per subject
        "images": sorted((frame, name) for frame, name in filenames.items() if name),
    }


def _to_utc(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series.str.replace(" UTC", "", regex=False), utc=True, errors="coerce")


def parse_export(export_df: pd.DataFrame) -> Dict[str, pd.DataFrame]:
    """Turn raw export rows into dataframes shaped like the database tables."""
    df = export_df.copy()
    df["classification_id"] = df["classification_id"].astype("int64")
    df["created_at_ts"] = _to_utc(df["created_at"])

    metadata = df["metadata"].apply(json.loads)
    subject_info = df["subject_data"].apply(_parse_subject_data)

    classifications = pd.DataFrame(
        {
            "classification_id": df["classification_id"],
            "subject_id": [s["subject_id"] for s in subject_info],
            "workflow_id": df["workflow_id"].astype("int64"),
            "workflow_name": df["workflow_name"],
            "workflow_version": df["workflow_version"],
            "user_id": pd.to_numeric(df["user_id"], errors="coerce").astype("Int64"),
            "created_at": df["created_at_ts"],
            "started_at": pd.to_datetime(metadata.apply(lambda m: m.get("started_at")), utc=True, errors="coerce"),
            "finished_at": pd.to_datetime(metadata.apply(lambda m: m.get("finished_at")), utc=True, errors="coerce"),
            "gold_standard": df["gold_standard"].apply(
                lambda v: None if pd.isna(v) else str(v).strip().lower() == "true"
            ),
            # The export's `expert` column holds a username; only keep whether it was set
            "expert": df["expert"].notna(),
        }
    )

    annotation_rows = []
    for classification_id, raw in zip(df["classification_id"], df["annotations"]):
        annotation_rows.extend(parse_annotations(int(classification_id), raw))
    annotation_columns = [
        "classification_id", "annotation_index", "task_id", "task_type", "choice",
        "how_many", "behaviors", "young_present", "antlers_present", "snow_depth",
        "precipitation", "answers", "answer_text", "presence",
    ]
    annotations = pd.DataFrame(annotation_rows, columns=annotation_columns)

    # Subjects: keep the most recent export row for each subject
    subject_rows = pd.DataFrame(list(subject_info))
    subject_rows["created_at_ts"] = df["created_at_ts"].values
    subject_rows = subject_rows.sort_values("created_at_ts")

    subjects = subject_rows.drop_duplicates("subject_id", keep="last")[
        ["subject_id", "images"]
    ]
    subject_images = pd.DataFrame(
        [
            {"subject_id": subject_id, "frame": frame, "image_filename": name}
            for subject_id, images in zip(subjects["subject_id"], subjects["images"])
            for frame, name in images
        ],
        columns=["subject_id", "frame", "image_filename"],
    )
    subjects = subjects.drop(columns="images")

    return {
        "zooniverse_subjects": subjects.reset_index(drop=True),
        "zooniverse_subject_images": subject_images,
        "zooniverse_classifications": classifications,
        "zooniverse_annotations": annotations,
    }


# ---------------------------------------------------------------------------
# Formatting for COPY (JSONB, TEXT[], timestamps)
# ---------------------------------------------------------------------------


def _pg_array(values) -> Optional[str]:
    if values is None or (not isinstance(values, list) and pd.isna(values)):
        return None
    escaped = [str(v).replace("\\", "\\\\").replace('"', '\\"') for v in values]
    return "{" + ",".join(f'"{v}"' for v in escaped) + "}"


def _json_or_none(value) -> Optional[str]:
    if value is None or (not isinstance(value, (dict, list)) and pd.isna(value)):
        return None
    return json.dumps(value)


def prepare_for_database(tables: Dict[str, pd.DataFrame]) -> Dict[str, pd.DataFrame]:
    out = {name: df.copy() for name, df in tables.items()}
    out["zooniverse_annotations"]["answers"] = out["zooniverse_annotations"]["answers"].apply(_json_or_none)
    out["zooniverse_annotations"]["behaviors"] = out["zooniverse_annotations"]["behaviors"].apply(_pg_array)
    for name, df in out.items():
        for column in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[column]):
                df[column] = df[column].apply(lambda t: None if pd.isna(t) else t.isoformat())
    return out


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def summarize(tables: Dict[str, pd.DataFrame], known_species: Optional[set] = None) -> None:
    classifications = tables["zooniverse_classifications"]
    annotations = tables["zooniverse_annotations"]
    print("\nClassifications by workflow:")
    print(
        classifications.groupby(["workflow_id", "workflow_name"])
        .agg(classifications=("classification_id", "size"),
             first=("created_at", "min"), last=("created_at", "max"))
        .to_string()
    )
    for name, df in tables.items():
        print(f"  {name}: {len(df):,} rows")

    survey = annotations[annotations["task_type"] == "survey"]
    print(f"\nSpecies choices ({survey['choice'].nunique()} distinct):")
    print(survey["choice"].value_counts().to_string())

    presence = annotations.loc[annotations["presence"].notna() | annotations["answer_text"].notna(), "presence"]
    if not presence.empty:
        print("\nNormalized 'is there an animal?' answers:")
        print(presence.value_counts(dropna=False).to_string())

    if known_species is not None:
        unknown = sorted(set(survey["choice"].dropna()) - known_species)
        if unknown:
            print(
                f"\nNOTE: {len(unknown)} species choice(s) aren't in animal_species yet "
                f"(stored as-is in zooniverse_annotations; add them before final classification): {unknown}"
            )

    subjects = tables["zooniverse_subjects"]
    images_per_subject = (
        tables["zooniverse_subject_images"].groupby("subject_id").size()
        .reindex(subjects["subject_id"], fill_value=0)
    )
    print("\nImages per subject:")
    print(images_per_subject.value_counts().sort_index().rename_axis("images").to_string())
    no_images = images_per_subject[images_per_subject == 0]
    if not no_images.empty:
        print(f"\nWARNING: {len(no_images)} subject(s) have no image filenames in subject_data.")


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

_RESOLVE_IMAGE_IDS_SQL = """
UPDATE zooniverse_subject_images si
SET image_id = i.image_id
FROM images i
WHERE si.image_id IS NULL AND i.image_id = si.image_filename
"""


def load_to_database(tables: Dict[str, pd.DataFrame]) -> None:
    import database_helpers

    db_tables = prepare_for_database(tables)

    # Order matters for foreign keys: subjects -> classifications -> annotations
    print("\nUpserting zooniverse_subjects")
    database_helpers.upsert_from_df(
        db_tables["zooniverse_subjects"], "zooniverse_subjects",
        pkeys=["subject_id"], use_custom_na_rep=True,
    )
    print("Upserting zooniverse_subject_images")
    database_helpers.upsert_from_df(
        db_tables["zooniverse_subject_images"], "zooniverse_subject_images",
        pkeys=["subject_id", "frame"], use_custom_na_rep=True,
    )
    print("Linking subject image filenames to the images table")
    database_helpers.execute(ENVIRONMENT, _RESOLVE_IMAGE_IDS_SQL)

    print("Inserting new zooniverse_classifications")
    database_helpers.upsert_from_df(
        db_tables["zooniverse_classifications"], "zooniverse_classifications",
        pkeys=["classification_id"], use_custom_na_rep=True, do_nothing_on_conflict=True,
    )
    print("Inserting new zooniverse_annotations")
    database_helpers.upsert_from_df(
        db_tables["zooniverse_annotations"], "zooniverse_annotations",
        pkeys=["classification_id", "annotation_index"], use_custom_na_rep=True,
        do_nothing_on_conflict=True,
    )

    linked = database_helpers.run_query(
        ENVIRONMENT,
        "SELECT count(*) AS images, count(image_id) AS linked FROM zooniverse_subject_images",
    )[0]
    print(
        f"\nDone. {linked.linked:,} of {linked.images:,} subject images are linked to the images table "
        "(older subjects use legacy filenames that aren't in images)."
    )


def _existing_classification_ids() -> set:
    import database_helpers

    return set(
        database_helpers.get_list(ENVIRONMENT, "SELECT classification_id FROM zooniverse_classifications")
    )


def _known_species() -> set:
    import database_helpers

    return set(
        database_helpers.get_list(ENVIRONMENT, "SELECT animal_common_name_code FROM animal_species")
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def read_export(path: str) -> pd.DataFrame:
    header = pd.read_csv(path, nrows=0).columns
    missing = [c for c in EXPORT_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"{path} doesn't look like a Zooniverse classification export; missing {missing}")
    return pd.read_csv(path, usecols=EXPORT_COLUMNS, dtype=str)


def get_args():
    parser = argparse.ArgumentParser(
        description="Load new classifications from a Zooniverse classification export into the database"
    )
    parser.add_argument("--classifications-csv", required=True, help="path to the Zooniverse classification export CSV")
    parser.add_argument("--dry-run", action="store_true", default=False, help="parse and summarize only; don't touch the database")
    parser.add_argument("--output-dir", default=None, help="optionally write the parsed tables as CSVs here for inspection")
    parser.add_argument("--workflow-ids", nargs="+", type=int, default=None, help="only load these workflow ids")
    return parser.parse_args()


if __name__ == "__main__":
    args = get_args()
    print(f"Reading {args.classifications_csv}")
    export_df = read_export(args.classifications_csv)
    print(f"{len(export_df):,} classifications in export")

    if args.workflow_ids:
        export_df = export_df[export_df["workflow_id"].astype(int).isin(args.workflow_ids)]
        print(f"{len(export_df):,} in workflow(s) {args.workflow_ids}")

    known_species = None
    if not args.dry_run:
        existing = _existing_classification_ids()
        export_df = export_df[~export_df["classification_id"].astype("int64").isin(existing)]
        print(f"{len(existing):,} already in database; {len(export_df):,} new to load")
        known_species = _known_species()

    if export_df.empty:
        print("Nothing new to load.")
        raise SystemExit(0)

    tables = parse_export(export_df)
    summarize(tables, known_species)

    if args.output_dir:
        os.makedirs(args.output_dir, exist_ok=True)
        for name, df in prepare_for_database(tables).items():
            path = os.path.join(args.output_dir, f"{name}.csv")
            df.to_csv(path, index=False)
        print(f"\nWrote parsed tables to {os.path.abspath(args.output_dir)}")

    if args.dry_run:
        print("\nDry run: database not updated.")
    else:
        load_to_database(tables)
