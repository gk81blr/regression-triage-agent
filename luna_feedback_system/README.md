# Test-Failure Triage
### Agentic AI Capstone Project · FastAPI + RAG + Jira

Turns a weekly regression run (10,000+ failed tests in one Excel file) into a small number of
Jiras. Failures are classified with a rules sheet the QA team maintains, grouped so one root
problem becomes one Jira, and **Application issues get an AI root cause and suggested fix**
based on the image's code change documents and the GPPDRun instance log.

```
Excel → rules sheet → group → Application only: bug docs + instance log + AI → Jira (dry run) → report
```

| Classification | Grouped by | AI? |
|---|---|---|
| Application | product | Yes — suspect bug, root cause, suggested fix |
| Environment | database | No |
| Testware | test set | No |
| Unclassified (no rule) | product | No — listed in the report so QA can add a rule |

---

## Project structure

```
luna_feedback_system/
├── api.py                     ← FastAPI: upload an event, read reports, serves the web page
├── web/index.html             ← triage web page (no build step, no extra libraries)
├── requirements.txt
├── .env                       ← keys and settings (not in git)
├── triage/
│   ├── config.py              ← settings from .env
│   ├── loader.py              ← read the event Excel, parse <build>_PI<image>_<date>
│   ├── rules.py               ← rules sheet matching
│   ├── grouping.py            ← classify + group + fingerprint
│   ├── bug_index.py           ← index code change docs, rank suspect bugs (RAG retrieval)
│   ├── docreader.py           ← read .doc / .docx / .txt
│   ├── instance_log.py        ← fetch GPPDRun log, keep error lines
│   ├── masking.py             ← hide personal data before the AI
│   ├── analyzer.py            ← AI root cause + fix (Application only), with guardrails
│   ├── jira_out.py            ← Jira tickets (dry run by default)
│   ├── store.py               ← SQLite: events, groups, fingerprints, bug_index
│   ├── pipeline.py            ← runs everything for one event file
│   └── cleanup.py             ← delete an image's data after it is posted
├── scripts/make_triage_sample.py  ← generates sample data
├── triage_data/
│   ├── rules.xlsx             ← rules sheet (QA team edits this)
│   ├── sample_events/         ← sample event file
│   ├── bugs/pi56/<product>/<bug>/codechange.doc   ← sample shared folder
│   ├── instance_logs/         ← sample GPPDRun logs
│   ├── uploads/               ← files uploaded through the API
│   └── triage.db              ← SQLite database
└── outputs/triage/<event>/    ← report.md, report.json, jiras.json, groups.json
```

---

## Setup

```bash
pip install -r requirements.txt
```

`.env` (in this folder):
```env
openai_key=sk-...               # or openai_key2 / OPENAI_API_KEY / LLM_API_KEY
OPENAI_MODEL=gpt-4o-mini        # or gpt-6-luna / the enterprise model
```
Without a key, everything runs and a rule-based suspect ranking replaces the AI analysis.

---

## Running

### Command line
```bash
python scripts/make_triage_sample.py
python -m triage.pipeline triage_data/sample_events/R1_PI56_210626.xlsx
```
Open `outputs/triage/R1_PI56_210626/report.md` (VS Code: `Ctrl+Shift+V` for preview).

### API
```bash
uvicorn api:app --port 8001
```
Open **http://localhost:8001** for the triage page: upload an event Excel, watch progress, and see the
summary, Application issues (AI root cause, suggested fix, similar past fixes), the Jira list with filters,
and errors that need a rule. The raw API (Swagger) is at http://localhost:8001/docs.

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Server up, AI enabled, model, Jira dry run |
| POST | `/triage/events` | Upload a test-run Excel; triage runs in the background |
| GET | `/triage/status` | `running` / `completed` / `failed`, with progress |
| GET | `/triage/events` | Events processed so far |
| GET | `/triage/events/{event}` | Full report (JSON) |
| GET | `/triage/events/{event}/jiras` | Jira tickets for the event |
| GET | `/triage/events/{event}/report.md` | Readable report |

### VS Code
`Ctrl+Shift+D` → pick an entry (run sample event, API server, regenerate sample data, cleanup dry run) → `F5`.

---

## Configuration (`.env`)

| Setting | Default | Meaning |
|---|---|---|
| `LLM_API_KEY` / `OPENAI_API_KEY` / `openai_key` / `openai_key2` | — | Enables the AI analysis (first one with a value is used) |
| `LLM_BASE_URL` | OpenAI | Any OpenAI-compatible endpoint (enterprise gateway, Azure gateway, Ollama, vLLM) |
| `LLM_MODEL` / `OPENAI_MODEL` | `gpt-4o-mini` | Model for the Application analysis |
| `BUGS_ROOT` | `triage_data/bugs` | Shared folder: `<BUGS_ROOT>/pi56/<product>/<bug>/codechange.doc` |
| `INSTANCE_LOG_LINK_TEMPLATE` | `triage_data/instance_logs/{database}/{product}.log` | Link/path to the GPPDRun log; `{database}` `{product}` `{event}` `{test_id}` |
| `TRIAGE_RULES_FILE` | `triage_data/rules.xlsx` | Rules sheet |
| `TRIAGE_MASK_PII` | `true` | Mask names, employee IDs, tax IDs, amounts before sending to the AI |
| `TRIAGE_MAX_SUSPECTS` | `5` | Suspect bug documents sent to the AI per issue |
| `TRIAGE_MAX_LOGS_PER_GROUP` | `3` | Instance logs fetched per issue |
| `JIRA_DRY_RUN` | `true` | `false` creates real Jira issues (uses `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT_KEY`) |

`.env` is read once when Python starts — restart the API server after changing it.
`.doc` files are read with Microsoft Word (macros disabled) via `pywin32`, or LibreOffice if Word is not installed.

---

## Retrieval (RAG): two kinds of search

| Search | Source | Method | Used for |
|---|---|---|---|
| **Suspect bugs** | Current image: `pi56/<product>/*/codechange.doc` | Exact PeopleSoft object names (log ↔ document) + keywords | Evidence: which change caused the failure |
| **Similar past fixes** | Older images: `pi55`, `pi54`, … same product | **ChromaDB vector search** (embeddings) | Reference: how a similar problem was fixed before |

Both read the shared folder directly — drop or update a `codechange.doc` and the next run picks it up
(only new or changed documents are re-read / re-embedded). The vector store lives in `triage_data/chroma/`.
Past fixes may shape the suggested fix but are never used as evidence of the cause.

**Hybrid search (semantic + BM25).** Past fixes are found by two rankings fused together
(`triage/hybrid.py`):

- **Vector search** (embeddings in ChromaDB) finds a past fix described in different words.
- **BM25 keyword search** finds exact tokens that embeddings blur: object names such as
  `GPIN_TDS_RULE`, record names and error codes.
- **Reciprocal Rank Fusion** merges the two by rank position (`1 / (60 + rank)` per list), so the
  two score scales never need tuning.

A case is kept if its vector similarity clears the cut-off, or if it shares an exact object name with
the error (common words alone never qualify). Each match reports `similarity`, `bm25`, `rrf`,
`shared_objects` and `retrieval` (`semantic`, `keyword` or `semantic+keyword`). Tests:
`pytest tests/test_hybrid.py` (no API key needed).

| Setting | Default | Meaning |
|---|---|---|
| `PAST_FIXES_ENABLED` | `true` | Turn the past-fix search on/off |
| `EMBEDDING_PROVIDER` | `openai` | `openai` (uses the API key) or `local` (downloads a small model once; text stays on the machine) |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model when provider is `openai` |
| `PAST_FIXES_TOP_K` | `3` | Past fixes retrieved per issue |
| `PAST_FIXES_MIN_SIMILARITY` | `0.50` | Cut-off (0–1); tune on real data |
| `PAST_FIXES_HYBRID` | `true` | Fuse BM25 keyword ranking with vector ranking; `false` = vector only |
| `RRF_K` | `60` | Reciprocal Rank Fusion constant |

Sample older-image documents: `python scripts/make_past_fixes_docs.py` (creates `pi55`).

---

## AI quality evaluation (DeepEval)

The root-cause analysis is non-deterministic, so it is evaluated on **distributions over repeated runs**, not one shot.

- **Golden set** `evals/golden_cases.json` (versioned): clear regressions (India, Canada), a refusal case
  (no documents → must not invent a bug) and a decoy case (timeout log → must not blame the TDS bug). Each case has a **risk tier**.
- **Rubric metrics** (`evals/metrics.py`):
  - deterministic (DeepEval custom metrics): schema compliance, suspect correctness, quote groundedness,
    refusal behaviour, key-facts coverage
  - LLM judge (DeepEval): `GEval` root-cause correctness vs expected answer, `FaithfulnessMetric` against the retrieved evidence
- **Gate by risk tier** (`evals/harness.py`): high = every run must pass and std ≤ 0.15; medium = mean ≥ threshold and std ≤ 0.25; low = mean only.
- **Failure types:** *pipeline* (evidence missing — retrieval/data) vs *model* (evidence was there).
- **Drift:** each run is appended to `evals/history.jsonl` with model, prompt hash and golden-set version;
  a metric dropping > 0.10 vs the previous run of the same golden set is flagged.

```bash
python -m evals.harness --repeats 3                 # report in outputs/evals/<run>/report.md
python -m evals.harness --no-judge                  # deterministic metrics only (cheaper)
$env:RUN_AI_EVALS="1"; python -m pytest evals -v    # quality gate as pytest (skipped unless enabled)
```
Settings: `EVAL_REPEATS` (3), `EVAL_JUDGE_MODEL` (`gpt-4o-mini`). Telemetry from DeepEval and ChromaDB is switched off.

---

## Learning from analysts (checked before every LLM call)

Analysts record their decisions on the triage page:
- **Analyst review** on each Application issue: AI was *correct / partly right / wrong*, confirmed bug, actual root cause, fix.
- **Classification** column on every Jira row: change Application / Environment / Testware.

Each run then consults that history **before** calling the LLM:

| Situation | What happens |
|---|---|
| Same problem, root cause confirmed by an analyst | Analyst's answer reused — **no AI call** |
| Same problem, AI suspect marked wrong | That bug is excluded from the candidates |
| Same problem, reclassified by an analyst | Analyst's classification wins over the rules sheet (recorded in the Jira) |
| Similar problem confirmed earlier (same product, shared objects / error, any image) | Top 3 **analyst learnings** go into the prompt as trusted reference |
| Same error reclassified by analysts | Listed under **Suggested rules** — add it to `rules.xlsx` |

Learnings still don't replace evidence: the suspect bug and quotes must come from the current failure.
Feedback is kept across images (it is knowledge); stored in table `analyst_feedback`.
API: `POST /triage/feedback`, `GET /triage/feedback?fingerprint=…`

---

## Self-healing with a page object model (human in the loop)

**Page object model (POM).** Playwright opens each page once and stores its elements under readable names in
`triage_data/selfheal/pom/<PAGE>.json` — e.g. `element_name: id GP_PIN_PIN_NM$0, label "Element Name", type text, row 0`.
The POM is the single source of truth for page objects. `capture` only **adds** new elements; existing ids change
**only** through an approved proposal.

**When a failure says** *"The field refered GP_PIN_PIN_NM$0 does not exist"* or *"Object not found: id=…"*:
1. The old id is looked up in the POM → page `GP_PIN`, element `element_name`.
2. **Playwright re-scrapes** that page on the failing image (`pages.json` → URL; classic `TargetContent` iframe handled).
3. The element is matched by label + id similarity + same type + same row. Only a confident, unambiguous match counts.
4. A **proposal** is created with status **pending**. **Nothing is changed.**

**A person reviews it** — on the triage page ("Self-healing review", name required, confirmation before applying), or the CLI:
- **Approve** → POM updated, then the change goes to the **PTF target**: exported PTF script files updated
  (originals in `selfheal/backups/`) and a row added to `selfheal/approved_changes.csv` (who, when, old → new, files).
- **Reject** → nothing changes; the failure stays for investigation (e.g. the field was really removed).

Not proposed (needs investigation): id still on the page, field removed, ambiguous match, id not in the POM.

> **PTF:** PTF stores tests in its own repository; there is no supported way to edit them from outside.
> `_apply_to_ptf_target()` in `triage/selfheal.py` is the single place to plug in your team's PTF process
> (export/import or a change package). Until then, use `approved_changes.csv` as the list to apply in PTF.

```bash
python scripts/make_selfheal_sample.py                   # sample pages pi55/pi56, scripts, event
python -m triage.selfheal capture --image 55            # build the POM from the old image
python -m triage.pipeline triage_data/sample_events/R1_PI56_150726_selfheal.xlsx   # creates proposals
python -m triage.selfheal list --status pending
python -m triage.selfheal approve 1 --by "Sam"          # or: reject 1 --by "Sam" --note "field removed"
```

| Setting | Default | Meaning |
|---|---|---|
| `SELF_HEAL_ENABLED` | `true` | Create proposals during triage |
| `SELF_HEAL_SCRIPTS_DIR` | `triage_data/selfheal/test_scripts` | PTF target: exported scripts containing field ids |
| `SELF_HEAL_PAGES_FILE` | `triage_data/selfheal/pages.json` | Page name → URL, with `{image}` |
| `SELF_HEAL_MIN_SCORE` / `SELF_HEAL_MARGIN` | `0.75` / `0.10` | Confidence needed, and lead over the 2nd-best match |
| `SELF_HEAL_HEADLESS` | `true` | `false` shows the browser while it works |
| `PIA_USER` / `PIA_PASSWORD` | — | Only for real PeopleSoft pages: signs in on the classic sign-in page (untested) |

API: `GET /selfheal/proposals?status=pending`, `POST /selfheal/proposals/{id}/approve` or `/reject` with `{"by": "...", "note": "..."}`.

---

## Image lifecycle and cleanup
Event names follow `<build>_PI<image>_<date>` (e.g. `I1_PI56_150326`, `R1_PI56_210626`, `R2_PI56_020726`).
All weekly runs of one image share one Jira per problem; a new image starts with new Jiras.
When the image is posted, delete its data:
```bash
python -m triage.cleanup --image 56          # dry run: shows what would be deleted
python -m triage.cleanup --image 56 --yes    # deletes database rows, uploads and reports for PI56
```
Jira issues, the shared bug folder and other images are never touched.

---

## Troubleshooting

| Issue | Fix |
|---|---|
| `No module named ...` | Use the project's `.venv` Python |
| Report says "No LLM API key set" | Check the key name in `.env`; restart the API server |
| `model ... does not exist` | Set `OPENAI_MODEL=gpt-4o-mini` |
| `Missing column(s)` | Excel headers must match: event name, error log, product, test set name, test id, testcase description, Tester, QA manager, Database, Date |
| `Could not read codechange.doc` | Install Microsoft Word, or LibreOffice |
| Browser shows Swagger or "Not Found" instead of the triage page | Restart the API server so it loads the latest code |
