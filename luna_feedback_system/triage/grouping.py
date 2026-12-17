"""
Classify each failed row with the rules sheet, then group rows into one ticket-sized problem each.

Grouping key = classification + rule + normalised error + the rule's "Group by" value
  Application  → per product      (all GPPDRun failures for India = 1 group)
  Environment  → per database     (one H920P42 outage = 1 group, not 1,800)
  Testware     → per test set     (configurable in the rules sheet)
  Unclassified → per product, listed in the report so QA can add a rule
"""

import hashlib
import re
from dataclasses import dataclass, field

import pandas as pd

from .rules import UNCLASSIFIED, Rule, match

SAMPLE_SIZE = 3


def normalise_error(text: str) -> str:
    t = text.lower()
    t = re.sub(r"https?://\S+", "<url>", t)
    t = re.sub(r"'[^']*'|\"[^\"]*\"", "<str>", t)
    t = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27}\b", "<id>", t)
    t = re.sub(r"\b[a-z]+_[a-z0-9_]+\b", "<obj>", t)  # object names like gpin_earn_cd
    t = re.sub(r"\d+", "<n>", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class Group:
    group_id: str
    fingerprint: str
    classification: str
    rule_id: int | None
    pattern: str
    normalised_error: str
    group_by: str
    group_value: str
    action_for_agent: str
    suggested_action: str
    count: int
    errors: list[str]
    products: list[str]
    databases: list[str]
    test_sets: list[str]
    test_ids: list[str]
    testers: list[str]
    qa_managers: list[str]
    descriptions: list[str]
    analysis: dict = field(default_factory=dict)
    jira: dict = field(default_factory=dict)
    healing: list = field(default_factory=list)   # self-healing results for ids in this group
    reclassified: dict = field(default_factory=dict)  # set when an analyst changed the classification


def _uniq(series: pd.Series) -> list[str]:
    return sorted({v for v in series if v})


def classify_rows(df: pd.DataFrame, rules: list[Rule]) -> pd.DataFrame:
    """Adds classification / rule columns. Each distinct error text is matched once."""
    cache: dict[str, Rule | None] = {e: match(e, rules) for e in df["error_log"].unique()}
    df = df.copy()
    df["rule_id"] = df["error_log"].map(lambda e: cache[e].rule_id if cache[e] else 0)  # 0 = no rule
    df["classification"] = df["error_log"].map(lambda e: cache[e].classification if cache[e] else UNCLASSIFIED)
    df["norm_error"] = df["error_log"].map(normalise_error)
    df["group_by"] = df["error_log"].map(lambda e: cache[e].group_by if cache[e] else "product")
    df["group_value"] = [r[r["group_by"]] for r in df.to_dict("records")]
    return df


def build_groups(df: pd.DataFrame, rules: list[Rule], event_name: str, image: int | None) -> list[Group]:
    """Fingerprints include the image: the same problem in pi56 and pi57 is two different problems,
    while I1 / R1 / R2 runs of the same image share one Jira per problem."""
    rules_by_id = {r.rule_id: r for r in rules}
    groups = []
    keys = ["classification", "rule_id", "norm_error", "group_by", "group_value"]
    for (cls, rid, norm, gby, gval), g in df.groupby(keys, sort=False):
        rule = rules_by_id.get(rid)
        # Rule-matched groups share a fingerprint across all variants of the message;
        # unclassified ones are keyed by their normalised text.
        basis = f"pi{image}|" + (f"{cls}|rule{rid}|{gby}={gval}" if rule else f"{cls}|{norm}|{gby}={gval}")
        fingerprint = hashlib.sha1(basis.encode()).hexdigest()[:12]
        groups.append(Group(
            group_id=f"{event_name}:{fingerprint}",
            fingerprint=fingerprint,
            classification=cls,
            rule_id=rid or None,
            pattern=rule.pattern if rule else "",
            normalised_error=norm,
            group_by=gby,
            group_value=gval,
            action_for_agent=rule.action_for_agent if rule else "Add a rule for this error",
            suggested_action=rule.suggested_action if rule else "",
            count=len(g),
            errors=_uniq(g["error_log"])[:SAMPLE_SIZE],
            products=_uniq(g["product"]),
            databases=_uniq(g["database"]),
            test_sets=_uniq(g["test_set_name"]),
            test_ids=_uniq(g["test_id"]),
            testers=_uniq(g["tester"]),
            qa_managers=_uniq(g["qa_manager"]),
            descriptions=_uniq(g["testcase_description"])[:SAMPLE_SIZE],
        ))
    # Rule-matched variants (e.g. "field refered X" / "field referred Y") collapse into one group
    merged: dict[str, Group] = {}
    for grp in groups:
        if grp.fingerprint in merged:
            m = merged[grp.fingerprint]
            m.count += grp.count
            for attr in ("errors", "products", "databases", "test_sets", "test_ids", "testers",
                         "qa_managers", "descriptions"):
                setattr(m, attr, sorted(set(getattr(m, attr)) | set(getattr(grp, attr))))
            m.errors, m.descriptions = m.errors[:SAMPLE_SIZE], m.descriptions[:SAMPLE_SIZE]
        else:
            merged[grp.fingerprint] = grp
    order = {"application": 0, "environment": 1, "testware": 2}
    return sorted(merged.values(),
                  key=lambda x: (order.get(x.classification.split()[0].lower(), 3), -x.count))
