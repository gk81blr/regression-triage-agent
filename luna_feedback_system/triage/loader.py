"""
Load an event Excel file into a clean DataFrame and parse the event name.
Expected columns (header names are matched loosely):
  event name | error log | product | test set name | test id | testcase description |
  Tester | QA manager | Database | Date
"""

import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

COLUMNS = {
    "event_name": ["event name", "event"],
    "error_log": ["error log", "error", "error message"],
    "product": ["product"],
    "test_set_name": ["test set name", "test set"],
    "test_id": ["test id", "testid"],
    "testcase_description": ["testcase description", "test case description", "description"],
    "tester": ["tester"],
    "qa_manager": ["qa manager", "manager"],
    "database": ["database", "db"],
    "date": ["date"],
}
REQUIRED = ["event_name", "error_log", "product", "test_set_name", "test_id", "database"]


@dataclass
class EventInfo:
    name: str
    build: str | None   # major build within the image: "I1", "R1", "R2"
    image: int | None   # 56  (from "PI56")
    date: str | None    # "210626"


def parse_event_name(name: str) -> EventInfo:
    """<build>_PI<image>_<date>, e.g. I1_PI56_150326, R1_PI56_210626, R2_PI56_020726."""
    bld = re.match(r"\s*([A-Za-z]+\d+)_", name)
    img = re.search(r"PI(\d+)", name, re.IGNORECASE)
    dt = re.search(r"(\d{6})\s*$", name)
    return EventInfo(
        name=name,
        build=bld.group(1).upper() if bld and not bld.group(1).upper().startswith("PI") else None,
        image=int(img.group(1)) if img else None,
        date=dt.group(1) if dt else None,
    )


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", str(h).strip().lower())


def load_event_file(path: Path) -> pd.DataFrame:
    raw = pd.read_excel(path, dtype=str)
    lookup = {_norm(c): c for c in raw.columns}
    rename = {}
    for target, aliases in COLUMNS.items():
        for a in aliases:
            if a in lookup:
                rename[lookup[a]] = target
                break
    df = raw.rename(columns=rename)
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"Missing column(s) in {path.name}: {missing}. Found: {list(raw.columns)}")
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = ""
    df = df[list(COLUMNS)].fillna("")
    for c in df.columns:
        df[c] = df[c].astype(str).str.strip()
    # drop blank rows (the sheet often has an empty row under the header)
    df = df[(df["error_log"] != "") | (df["test_id"] != "")].reset_index(drop=True)
    return df
