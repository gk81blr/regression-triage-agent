"""
api.py — Test-failure triage · FastAPI backend
Run with:  uvicorn api:app --port 8001
Docs at:   http://localhost:8001/docs
"""

import json
import threading
import traceback
from datetime import datetime
from pathlib import Path

from typing import Literal, Optional

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from triage import config, store

app = FastAPI(
    title="Test-Failure Triage",
    description=(
        "Upload a test-run Excel file. Failures are classified with the rules sheet, grouped, "
        "and turned into Jiras (dry run by default). Application issues get an AI root cause "
        "and suggested fix."
    ),
    version="2.0.0",
)

# ── run state (one triage run at a time) ─────────────────────────────────────
_triage_lock = threading.Lock()
_triage_state: dict = {"status": "idle", "file": None, "started_at": None, "finished_at": None,
                       "progress": [], "events": [], "error": None}


def _run_triage(path: Path) -> None:
    try:
        from triage import pipeline

        reports = pipeline.run_event_file(path, progress=_triage_state["progress"].append)
        _triage_state.update(status="completed", events=[r["event"] for r in reports])
    except Exception as e:  # noqa: BLE001
        _triage_state.update(status="failed", error=f"{e}\n{traceback.format_exc()}")
    finally:
        _triage_state["finished_at"] = datetime.now().isoformat(timespec="seconds")
        _triage_lock.release()


def _triage_output(event_name: str, filename: str) -> Path:
    path = config.OUTPUT_DIR / Path(event_name).name / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"No triage output for event {event_name!r}.")
    return path


# ── routes: system ───────────────────────────────────────────────────────────
WEB_PAGE = Path(__file__).resolve().parent / "web" / "index.html"


@app.get("/", include_in_schema=False)
def root():
    """The triage web page: upload, progress, results. Swagger stays at /docs."""
    return FileResponse(WEB_PAGE, media_type="text/html")


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "ai_enabled": bool(config.LLM_API_KEY), "llm_model": config.LLM_MODEL,
            "jira_dry_run": config.JIRA_DRY_RUN}


# ── routes: triage ───────────────────────────────────────────────────────────
@app.post("/triage/events", status_code=202, tags=["triage"],
          summary="Upload test-run Excel and triage it")
async def upload_event(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    """Upload a test-run Excel file and triage it in the background.
    Poll GET /triage/status, then read GET /triage/events/{event_name}."""
    name = Path(file.filename or "").name
    if not name.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Upload an Excel file (.xlsx or .xls).")
    if not _triage_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A triage run is already in progress.")
    try:
        dest = config.UPLOAD_DIR / name
        dest.write_bytes(await file.read())
    except Exception:
        _triage_lock.release()
        raise
    _triage_state.update(status="running", file=name, started_at=datetime.now().isoformat(timespec="seconds"),
                         finished_at=None, progress=[], events=[], error=None)
    background_tasks.add_task(_run_triage, dest)
    return {"message": "Triage started.", "status_url": "/triage/status"}


@app.get("/triage/status", tags=["triage"])
def triage_status():
    return _triage_state


@app.get("/triage/events", tags=["triage"])
def list_triage_events():
    with store.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY processed_at DESC")]


@app.get("/triage/events/{event_name}", tags=["triage"])
def get_triage_report(event_name: str):
    return json.loads(_triage_output(event_name, "report.json").read_text(encoding="utf-8"))


@app.get("/triage/events/{event_name}/jiras", tags=["triage"])
def get_triage_jiras(event_name: str):
    return json.loads(_triage_output(event_name, "jiras.json").read_text(encoding="utf-8"))


@app.get("/triage/events/{event_name}/report.md", tags=["triage"], response_class=PlainTextResponse)
def get_triage_markdown(event_name: str):
    return _triage_output(event_name, "report.md").read_text(encoding="utf-8")


# ── routes: analyst feedback (learning before the LLM call) ──────────────────
class Feedback(BaseModel):
    fingerprint: str
    analyst: str
    event: str = ""
    image: Optional[int] = None
    product: str = ""
    classification: str = ""
    error: str = ""
    ai_verdict: str = ""          # correct | partly | wrong
    ai_suspect: str = ""
    confirmed_bug: str = ""
    root_cause: str = ""
    fix: str = ""
    reclassify_to: str = ""       # Application issue | Environment issue | Testware issue
    note: str = ""


@app.post("/triage/feedback", tags=["learning"])
def save_feedback(fb: Feedback):
    """Record what the analyst confirmed, corrected or reclassified. Used in the next runs before any LLM call."""
    from triage import learning

    try:
        return learning.record(fb.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/triage/feedback", tags=["learning"])
def get_feedback(fingerprint: Optional[str] = None):
    from triage import learning

    return learning.list_feedback(fingerprint)


# ── routes: self-healing review (human in the loop) ──────────────────────────
class Decision(BaseModel):
    by: str
    note: str = ""


@app.get("/selfheal/proposals", tags=["self-healing"])
def list_heal_proposals(status: Optional[Literal["pending", "approved", "rejected"]] = None):
    """Self-healing proposals. Nothing is changed until a person approves one."""
    from triage import selfheal

    return selfheal.list_proposals(status)


@app.post("/selfheal/proposals/{proposal_id}/{action}", tags=["self-healing"])
def decide_heal_proposal(proposal_id: int, action: Literal["approve", "reject"], decision: Decision):
    """Approve: update the page object model and apply the change to the PTF target (with backups).
    Reject: nothing is changed; the failure stays for investigation."""
    from triage import selfheal

    try:
        return selfheal.decide(proposal_id, action == "approve", decision.by, decision.note)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("api:app", host="127.0.0.1", port=8001, reload=True)
