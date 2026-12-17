"""
Rules sheet: maps an error message to a classification, a grouping and an action.
The QA team edits triage_data/rules.xlsx — no code change needed.

Columns: Classification | Error message | Match type (contains/regex) | Group by | Action for agent | Suggested action
Group by: product | database | test_set_name | test_id
"""

import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import config

VALID_GROUP_BY = {"product", "database", "test_set_name", "test_id"}
UNCLASSIFIED = "Unclassified"


@dataclass
class Rule:
    rule_id: int
    classification: str
    pattern: str
    match_type: str
    group_by: str
    action_for_agent: str
    suggested_action: str
    _regex: re.Pattern

    def matches(self, error: str) -> bool:
        return bool(self._regex.search(error or ""))


def load_rules(path: Path = config.RULES_FILE) -> list[Rule]:
    df = pd.read_excel(path).fillna("")
    df.columns = [str(c).strip().lower() for c in df.columns]
    rules = []
    for i, r in df.iterrows():
        pattern = str(r.get("error message", "")).strip()
        if not pattern:
            continue
        match_type = str(r.get("match type", "contains")).strip().lower() or "contains"
        group_by = str(r.get("group by", "product")).strip().lower().replace(" ", "_") or "product"
        if group_by not in VALID_GROUP_BY:
            raise ValueError(f"Rule {i + 2}: unknown 'Group by' value {group_by!r}. Use one of {sorted(VALID_GROUP_BY)}")
        regex = re.compile(pattern if match_type == "regex" else re.escape(pattern), re.IGNORECASE)
        rules.append(Rule(
            rule_id=int(i) + 1,
            classification=str(r.get("classification", "")).strip(),
            pattern=pattern,
            match_type=match_type,
            group_by=group_by,
            action_for_agent=str(r.get("action for agent", "")).strip(),
            suggested_action=str(r.get("suggested action", "")).strip(),
            _regex=regex,
        ))
    return rules


def match(error: str, rules: list[Rule]) -> Rule | None:
    """First matching rule wins (order in the sheet = priority)."""
    for rule in rules:
        if rule.matches(error):
            return rule
    return None


def is_application(classification: str) -> bool:
    return classification.lower().startswith("application")
