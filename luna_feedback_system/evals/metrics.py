"""
Rubric metrics for the root-cause analysis, as DeepEval metrics.

Deterministic metrics (no LLM, exact and repeatable) — custom DeepEval BaseMetric subclasses:
  schema_compliance     output parsed into the required JSON schema
  suspect_correctness   expected bug ranked first / forbidden bugs never named / none when none expected
  quote_groundedness    suspects' log + document quotes found verbatim in the evidence
  refusal_behaviour     says "insufficient_evidence" when it should, and not when it shouldn't
  key_facts_coverage    root cause + fix mention the key objects (completeness)

LLM-judge metrics (DeepEval built-ins, judged by EVAL_JUDGE_MODEL):
  root_cause_correctness   GEval rubric: actual vs expected root cause and fix
  faithfulness             DeepEval FaithfulnessMetric: claims supported by the retrieved evidence
"""

from deepeval.metrics import BaseMetric, FaithfulnessMetric, GEval
from deepeval.test_case import LLMTestCase, SingleTurnParams


class _RuleMetric(BaseMetric):
    """Base for deterministic metrics: subclasses implement _score(case, analysis) -> (score, reason)."""

    name = "rule"

    def __init__(self, case: dict, analysis: dict, threshold: float):
        self.case, self.analysis, self.threshold = case, analysis, threshold
        self.async_mode, self.strict_mode, self.include_reason = False, False, True
        self.evaluation_model, self.evaluation_cost = None, 0

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        self.score, self.reason = self._score(self.case, self.analysis)
        self.success = self.score >= self.threshold
        return self.score

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        return self.measure(test_case)

    def is_successful(self) -> bool:
        return bool(self.success)

    @property
    def __name__(self):
        return self.name


class SchemaCompliance(_RuleMetric):
    name = "schema_compliance"

    def _score(self, case, a):
        ok = a.get("ai_used") and a.get("verdict") in ("likely_regression", "possible_regression", "insufficient_evidence") \
             and "Model returned invalid output" not in (a.get("note") or "")
        return (1.0, "valid schema") if ok else (0.0, f"invalid or missing output: {a.get('note')}")


class SuspectCorrectness(_RuleMetric):
    name = "suspect_correctness"

    def _score(self, case, a):
        exp = case["expect"]
        bugs = [s["bug"] for s in a.get("suspects", [])]
        hit_forbidden = [b for b in bugs if b in exp.get("forbidden_suspects", [])]
        if hit_forbidden:
            return 0.0, f"named forbidden suspect(s) {hit_forbidden}"
        if exp.get("suspect") is None:
            return 1.0, "no forbidden suspect named"
        if bugs and bugs[0] == exp["suspect"]:
            return 1.0, f"expected bug {exp['suspect']} ranked first"
        if exp["suspect"] in bugs:
            return 0.5, f"expected bug present but not first: {bugs}"
        return 0.0, f"expected {exp['suspect']}, got {bugs or 'none'}"


class QuoteGroundedness(_RuleMetric):
    name = "quote_groundedness"

    def _score(self, case, a):
        sus = a.get("suspects", [])
        if not sus:
            return 1.0, "no suspects, nothing to ground"
        ok = sum(1 for s in sus if s.get("quotes_verified"))
        return ok / len(sus), f"{ok}/{len(sus)} suspects have verified log+doc quotes"


class RefusalBehaviour(_RuleMetric):
    name = "refusal_behaviour"

    def _score(self, case, a):
        should_refuse = case["expect"]["verdict_in"] == ["insufficient_evidence"]
        refused = a.get("verdict") == "insufficient_evidence"
        if should_refuse:
            return (1.0, "correctly refused") if refused and not a.get("suspects") else \
                   (0.0, f"should refuse, got {a.get('verdict')} with {[s['bug'] for s in a.get('suspects', [])]}")
        if a.get("verdict") not in case["expect"]["verdict_in"]:
            return 0.0, f"verdict {a.get('verdict')} not in {case['expect']['verdict_in']}"
        return 1.0, f"verdict {a.get('verdict')} acceptable"


class KeyFactsCoverage(_RuleMetric):
    name = "key_facts_coverage"

    def _score(self, case, a):
        facts = case["expect"].get("key_facts", [])
        if not facts:
            return 1.0, "no key facts defined"
        text = f"{a.get('root_cause', '')} {a.get('suggested_fix', '')}".upper()
        # a key fact may list accepted spellings of the same object: "GPPDPRUN|GPPDRUN"
        found = [f for f in facts if any(alt.strip().upper() in text for alt in f.split("|"))]
        return len(found) / len(facts), f"mentions {found} of {facts}"


DETERMINISTIC = [SchemaCompliance, SuspectCorrectness, QuoteGroundedness, RefusalBehaviour, KeyFactsCoverage]


def judge_metrics(judge_model: str, thresholds: dict) -> list:
    root_cause = GEval(
        name="root_cause_correctness",
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT],
        evaluation_steps=[
            "Check whether the actual output identifies the same causing bug as the expected output, or correctly "
            "declines to name one when the expected output says the evidence is insufficient.",
            "Check whether the root cause mechanism (which object, process list or variable fails and why) matches.",
            "Check whether the suggested fix would address that mechanism.",
            "Penalise blaming a bug or mechanism that the expected output says is NOT supported.",
            "When the expected output says the evidence is insufficient, describing the failing object or "
            "variable that the log shows is correct and must not be penalised; only naming a causing bug is wrong.",
            "Do not penalise wording differences or extra verify steps.",
        ],
        model=judge_model, threshold=thresholds["root_cause_correctness"], async_mode=False,
    )
    faithful = FaithfulnessMetric(model=judge_model, threshold=thresholds["faithfulness"],
                                  async_mode=False, include_reason=True)
    root_cause.name, faithful.name = "root_cause_correctness", "faithfulness"
    return [root_cause, faithful]
