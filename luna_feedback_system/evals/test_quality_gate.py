"""
AI quality gate as pytest tests — fails the build when a case misses its risk-tier thresholds.

It calls the real model (costs tokens), so it only runs when enabled:
  set RUN_AI_EVALS=1   (PowerShell: $env:RUN_AI_EVALS="1")
  python -m pytest evals -v
Optional: EVAL_REPEATS (default 3), EVAL_JUDGE_MODEL (default gpt-4o-mini).
"""

import json
import os

import pytest

from evals import harness

pytestmark = pytest.mark.skipif(os.environ.get("RUN_AI_EVALS") != "1",
                                reason="AI evals call the model; set RUN_AI_EVALS=1 to run them")

CASES = [c["id"] for c in json.loads(harness.GOLDEN.read_text(encoding="utf-8"))["cases"]]


@pytest.fixture(scope="module")
def evaluation():
    return harness.run(repeats=harness.DEFAULT_REPEATS, log=lambda m: None)


@pytest.mark.parametrize("case_id", CASES)
def test_case_meets_thresholds(evaluation, case_id):
    r = next(c for c in evaluation["cases"] if c["id"] == case_id)
    assert r["passed"], f"[{r['failure_type']} failure, {r['risk_tier']} risk] " + "; ".join(r["failures"])


def test_no_drift(evaluation):
    alerts = evaluation["summary"]["drift_alerts"]
    assert not alerts, "Quality dropped vs previous run: " + "; ".join(
        f"{a['case']}.{a['metric']} {a['before']}→{a['now']}" for a in alerts)
