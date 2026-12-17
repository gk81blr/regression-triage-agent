"""
SQLite storage for the prototype (same tables would move to PostgreSQL in production).

  events         one row per processed event
  groups         one row per failure group per event (analysis + jira as JSON)
  fingerprints   remembers each problem across the image's weekly runs → no duplicate Jiras
  bug_index      changed objects per bug document, cached by file modified time
  heal_proposals self-healing proposals waiting for / decided by a person (human in the loop)
  analyst_feedback what analysts confirmed, corrected or reclassified — reused before any LLM call

Lifecycle: everything is per image. When an image is posted, delete it with
  python -m triage.cleanup --image 56
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_name TEXT PRIMARY KEY, build TEXT, image INTEGER, event_date TEXT,
    source_file TEXT, total_rows INTEGER, total_groups INTEGER, processed_at TEXT
);
CREATE TABLE IF NOT EXISTS groups (
    group_id TEXT PRIMARY KEY, event_name TEXT, fingerprint TEXT, classification TEXT,
    group_by TEXT, group_value TEXT, count INTEGER, data TEXT
);
CREATE TABLE IF NOT EXISTS fingerprints (
    fingerprint TEXT PRIMARY KEY, image INTEGER, classification TEXT, first_seen_event TEXT,
    last_seen_event TEXT, times_seen INTEGER, jira_key TEXT
);
CREATE TABLE IF NOT EXISTS heal_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, event TEXT, image INTEGER,
    page TEXT, element TEXT, old_id TEXT, new_id TEXT, old_label TEXT, new_label TEXT,
    score REAL, candidates TEXT, scripts TEXT,
    status TEXT,                      -- pending | approved | rejected
    decided_by TEXT, decided_at TEXT, note TEXT, applied_files TEXT
);
CREATE TABLE IF NOT EXISTS analyst_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, event TEXT, image INTEGER,
    fingerprint TEXT, product TEXT, classification TEXT, error TEXT,
    ai_verdict TEXT,                  -- correct | partly | wrong | (empty when only reclassifying)
    ai_suspect TEXT,                  -- the AI's top suspect at the time
    confirmed_bug TEXT, root_cause TEXT, fix TEXT,
    reclassify_to TEXT,               -- analyst's classification, if different
    analyst TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS bug_index (
    image INTEGER, product TEXT, bug TEXT, doc_path TEXT, doc_mtime REAL,
    objects TEXT, text TEXT, indexed_at TEXT,
    PRIMARY KEY (image, product, bug)
);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
