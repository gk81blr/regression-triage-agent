"""
Fetch the GPPDRun / process instance log for a failure and keep only the useful lines.

Where the link comes from (first that works):
  1. a URL inside the "error log" cell
  2. INSTANCE_LOG_LINK_TEMPLATE in .env, e.g.  https://logs.example/{database}/{product}.log
"""

import re
from pathlib import Path

import httpx

from . import config

URL_RE = re.compile(r"https?://\S+")
ERROR_RE = re.compile(r"error|fail|abort|not resolved|no success|exception|ORA-\d+|null value|has no value",
                      re.IGNORECASE)
MAX_LINES = 40


def resolve_link(error_log: str, database: str, product: str, event: str, test_id: str = "") -> str:
    m = URL_RE.search(error_log or "")
    if m:
        return m.group(0)
    return config.INSTANCE_LOG_LINK_TEMPLATE.format(
        database=database, product=product, event=event, test_id=test_id)


def fetch(link: str, timeout: float = 20) -> str:
    if link.lower().startswith(("http://", "https://")):
        resp = httpx.get(link, timeout=timeout, follow_redirects=True)
        resp.raise_for_status()
        return resp.text
    return Path(link).read_text(encoding="utf-8", errors="replace")


def error_excerpt(text: str, context: int = 1) -> str:
    """Error lines plus one line of context around each, up to MAX_LINES."""
    lines = text.splitlines()
    keep: set[int] = set(range(min(3, len(lines))))  # header lines: process, instance, process list
    for i, line in enumerate(lines):
        if ERROR_RE.search(line):
            keep.update(range(max(0, i - context), min(len(lines), i + context + 1)))
    return "\n".join(lines[i] for i in sorted(keep)[:MAX_LINES])
