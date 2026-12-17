"""
Settings for the test-failure triage system. Everything can be overridden in .env.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# No third-party usage telemetry from ChromaDB or DeepEval (privacy; also avoids a posthog version clash)
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")

BASE_DIR = Path(__file__).resolve().parent.parent
# override=False: a real environment variable wins over an empty line in .env
load_dotenv(BASE_DIR / ".env", override=False)


def _env(key: str, default: str = "") -> str:
    val = os.environ.get(key, "").strip().strip('"').strip("'")
    return val or default


def _flag(key: str, default: bool) -> bool:
    return _env(key, str(default)).lower() in ("1", "true", "yes", "on")


DATA_DIR = Path(_env("TRIAGE_DATA_DIR", str(BASE_DIR / "triage_data")))
OUTPUT_DIR = Path(_env("TRIAGE_OUTPUT_DIR", str(BASE_DIR / "outputs" / "triage")))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = Path(_env("TRIAGE_DB", str(DATA_DIR / "triage.db")))

# Rules sheet maintained by the QA team
RULES_FILE = Path(_env("TRIAGE_RULES_FILE", str(DATA_DIR / "rules.xlsx")))

# Shared folder of code change documents:  <BUGS_ROOT>/pi56/<product>/<bug>/codechange.doc
BUGS_ROOT = Path(_env("BUGS_ROOT", str(DATA_DIR / "bugs")))

# Where the GPPDRun / process instance log lives. Placeholders: {database} {product} {event} {test_id}
# Can be a local/UNC path or an http(s) link. A URL inside the "error log" cell takes priority.
INSTANCE_LOG_LINK_TEMPLATE = _env(
    "INSTANCE_LOG_LINK_TEMPLATE", str(DATA_DIR / "instance_logs" / "{database}" / "{product}.log")
)

# LLM — any OpenAI-compatible endpoint (OpenAI, Azure via gateway, enterprise gateway, Ollama, vLLM)
# Key lookup order — the first name that has a value wins
LLM_API_KEY_NAMES = ["LLM_API_KEY", "OPENAI_API_KEY", "openai_key", "openai_key2"]
LLM_API_KEY = next((v for v in (_env(n) for n in LLM_API_KEY_NAMES) if v), "")
LLM_BASE_URL = _env("LLM_BASE_URL") or None
LLM_MODEL = _env("LLM_MODEL") or _env("OPENAI_MODEL") or "gpt-4o-mini"

# Similar past fixes: older images' code change docs in ChromaDB (vector search)
PAST_FIXES_ENABLED = _flag("PAST_FIXES_ENABLED", True)
CHROMA_DIR = Path(_env("CHROMA_DIR", str(DATA_DIR / "chroma")))
EMBEDDING_PROVIDER = _env("EMBEDDING_PROVIDER", "openai").lower()   # openai | local
EMBEDDING_MODEL = _env("EMBEDDING_MODEL", "text-embedding-3-small")  # used when provider = openai
PAST_FIXES_TOP_K = int(_env("PAST_FIXES_TOP_K", "3"))
# Tune on real data: same-domain payroll text scores ~0.4 even when unrelated
PAST_FIXES_MIN_SIMILARITY = float(_env("PAST_FIXES_MIN_SIMILARITY", "0.50"))
# Hybrid search: also rank by BM25 keywords (exact object names like GPIN_TDS_RULE), fused with
# the vector ranking by Reciprocal Rank Fusion. false = vector search only.
PAST_FIXES_HYBRID = _flag("PAST_FIXES_HYBRID", True)
RRF_K = int(_env("RRF_K", "60"))

# Self-healing for "object not found" failures (Playwright)
SELF_HEAL_ENABLED = _flag("SELF_HEAL_ENABLED", True)
SELF_HEAL_DIR = Path(_env("SELF_HEAL_DIR", str(DATA_DIR / "selfheal")))
SELF_HEAL_SCRIPTS_DIR = Path(_env("SELF_HEAL_SCRIPTS_DIR", str(SELF_HEAL_DIR / "test_scripts")))
SELF_HEAL_PAGES_FILE = Path(_env("SELF_HEAL_PAGES_FILE", str(SELF_HEAL_DIR / "pages.json")))
SELF_HEAL_HEADLESS = _flag("SELF_HEAL_HEADLESS", True)
SELF_HEAL_MIN_SCORE = float(_env("SELF_HEAL_MIN_SCORE", "0.75"))
SELF_HEAL_MARGIN = float(_env("SELF_HEAL_MARGIN", "0.10"))  # best must beat 2nd best by this much
SELF_HEAL_TRIGGER = _env("SELF_HEAL_TRIGGER",
                         r"field\s+refer+ed.*does not exist|object not found|element not found|no such element")

MASK_PII = _flag("TRIAGE_MASK_PII", True)
JIRA_DRY_RUN = _flag("JIRA_DRY_RUN", True)
MAX_SUSPECTS = int(_env("TRIAGE_MAX_SUSPECTS", "5"))
MAX_LOGS_PER_GROUP = int(_env("TRIAGE_MAX_LOGS_PER_GROUP", "3"))

JIRA_BASE_URL = _env("JIRA_BASE_URL").rstrip("/")
JIRA_EMAIL = _env("JIRA_EMAIL")
JIRA_API_TOKEN = _env("JIRA_API_TOKEN")
JIRA_PROJECT_KEY = _env("JIRA_PROJECT_KEY")

for _d in (DATA_DIR, OUTPUT_DIR, UPLOAD_DIR):
    _d.mkdir(parents=True, exist_ok=True)
