"""
Mask personal data before anything is sent to the AI.
Payroll logs can contain employee IDs, names, tax IDs and salary amounts.

Limitation: free-text names are only masked when they follow a "Name:" label.
Review real logs and extend PATTERNS before using production data.
"""

import re

from . import config

# Order matters: specific IDs first, so a broader pattern can't swallow part of them.
PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<EMAIL>"),
    (re.compile(r"\b(EMPLID|EMPL_ID|EMPLOYEE ID)\s*[=:]?\s*\w+", re.I), r"\1=<EMPLID>"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "<PAN>"),                    # India PAN
    # Title-case words only (Arjun Mehta), so labels like "PAN" or "SIN" are not taken as names
    (re.compile(r"\bName\s*:\s*[A-Z][a-z'-]+(?:\s+[A-Z][a-z'-]+){0,3}"), "Name: <NAME>"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "<SSN>"),                      # US SSN
    (re.compile(r"\b(SIN\s*)?\d{3}[ -]\d{3}[ -]\d{3}\b"), "<SIN>"),       # Canada SIN
    (re.compile(r"\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\b|\b\d+\.\d{2}\b"), "<AMOUNT>"),
]


def mask(text: str) -> str:
    if not config.MASK_PII or not text:
        return text
    for pattern, repl in PATTERNS:
        text = pattern.sub(repl, text)
    return text
