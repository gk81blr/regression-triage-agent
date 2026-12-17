"""
Self-healing with a Page Object Model (POM) and a human in the loop.

  POM     Playwright scrapes each page once and stores its elements under readable names:
            selfheal/pom/GP_PIN.json
              element_name: id GP_PIN_PIN_NM$0, label "Element Name", type text, row 0, verified PI55
          This is the single source of truth for page objects.

  FAILURE "Object not found: GP_PIN_PIN_NM$0" / "The field refered ... does not exist"
          1. find the element in the POM            → page GP_PIN, element element_name
          2. Playwright re-scrapes the page on the failing image
          3. match the POM element (label, type, row, id similarity)
          4. create a PROPOSAL with status "pending"  — NOTHING is changed yet

  REVIEW  A person approves or rejects each proposal (web page or CLI), with their name.
            approve → POM updated, then the change is applied to the PTF target
                      (exported PTF script files, with backups) + written to approved_changes.csv
            reject  → stays a failure for a person to investigate (e.g. field really removed)

CLI:
  python -m triage.selfheal capture --image 55                 build / refresh the POM from the pages
  python -m triage.selfheal propose --image 56 --id "GP_PIN_PIN_NM$0"
  python -m triage.selfheal list [--status pending]
  python -m triage.selfheal approve 3 --by "Sam"   |   reject 3 --by "Sam" --note "field removed"
"""

import argparse
import csv
import json
import os
import re
import shutil
import sys
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from . import config, store

POM_DIR = config.SELF_HEAL_DIR / "pom"
BACKUP_DIR = config.SELF_HEAL_DIR / "backups"
CHANGE_LIST = config.SELF_HEAL_DIR / "approved_changes.csv"
TRIGGER_RE = re.compile(config.SELF_HEAL_TRIGGER, re.IGNORECASE)
# PeopleSoft-style ids: RECORD_FIELD$row  (or any UPPER_CASE_ID)
ID_RE = re.compile(r"[A-Z#][A-Z0-9_#]*_[A-Z0-9_]+(?:\$\d+)?|[A-Z][A-Z0-9_]*\$\d+")
SCRIPT_EXT = {".txt", ".xml", ".ptf", ".csv", ".json", ".py", ".js", ".ts", ".yaml", ".yml"}

FIELDS_JS = r"""
() => [...document.querySelectorAll('input,select,textarea,button,a')]
  .filter(e => e.id && e.type !== 'hidden')
  .map(e => {
    let label = '';
    try { const l = document.querySelector('label[for="' + CSS.escape(e.id) + '"]'); if (l) label = l.innerText; } catch (x) {}
    if (!label && (e.type === 'button' || e.type === 'submit')) label = e.value || '';
    if (!label) label = e.getAttribute('aria-label') || e.getAttribute('title') || '';
    return { id: e.id, name: e.getAttribute('name') || '', tag: e.tagName.toLowerCase(),
             type: (e.type || '').toLowerCase(), label: label.replace(/[:*]\s*$/, '').trim(),
             title: e.getAttribute('title') || '' };
  })
"""


# ── small helpers ────────────────────────────────────────────────────────────
def is_trigger(error: str) -> bool:
    return bool(TRIGGER_RE.search(error or ""))


def extract_ids(error: str) -> list[str]:
    return list(dict.fromkeys(ID_RE.findall(error or "")))


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio()


def _stem(fid: str) -> str:
    return re.sub(r"\$\d+$", "", fid or "")


def _row(fid: str) -> str:
    m = re.search(r"\$(\d+)$", fid or "")
    return m.group(1) if m else ""


def _id_pattern(fid: str) -> re.Pattern:
    # exact id, not part of a longer id (GP_PIN_PIN_NM$0 must not match GP_PIN_PIN_NM$01)
    return re.compile(r"(?<![A-Za-z0-9_$#])" + re.escape(fid) + r"(?![A-Za-z0-9_$])")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _pages() -> dict:
    data = json.loads(config.SELF_HEAL_PAGES_FILE.read_text(encoding="utf-8"))
    return data.get("pages", data)


def page_url(page: str, image: int) -> str | None:
    tpl = _pages().get(page)
    if not tpl:
        return None
    pages_dir = (config.SELF_HEAL_DIR / "pages").as_posix()
    return tpl.replace("{image}", str(image)).replace("{pages_dir}", pages_dir)


def scripts_with(fid: str) -> list[Path]:
    """PTF target files (exported scripts) that contain this id."""
    root = config.SELF_HEAL_SCRIPTS_DIR
    if not root.is_dir():
        return []
    pat = _id_pattern(fid)
    hits = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in SCRIPT_EXT:
            try:
                if pat.search(p.read_text(encoding="utf-8", errors="ignore")):
                    hits.append(p)
            except OSError:
                pass
    return hits


# ── browser ──────────────────────────────────────────────────────────────────
class Browser:
    """One Playwright browser for a whole run."""

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=config.SELF_HEAL_HEADLESS)
        self._ctx = self._browser.new_context()
        return self

    def __exit__(self, *exc):
        self._browser.close()
        self._pw.stop()

    def _login_if_needed(self, page):
        """Classic PeopleSoft sign-in page (userid / pwd). Credentials come only from .env."""
        user, pwd = os.environ.get("PIA_USER"), os.environ.get("PIA_PASSWORD")
        if user and pwd and page.locator("#userid").count() and page.locator("#pwd").count():
            page.fill("#userid", user)
            page.fill("#pwd", pwd)
            page.press("#pwd", "Enter")
            page.wait_for_load_state("networkidle")

    def read_fields(self, url: str) -> list[dict]:
        page = self._ctx.new_page()
        try:
            page.goto(url, wait_until="load", timeout=60000)
            self._login_if_needed(page)
            frame = page.frame(name="TargetContent")   # classic PeopleSoft content frame
            if frame:
                frame.wait_for_load_state("load")
            return (frame or page.main_frame).evaluate(FIELDS_JS)
        finally:
            page.close()


# ── Page Object Model ────────────────────────────────────────────────────────
def _element_name(field: dict, taken: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (field["label"] or _stem(field["id"])).lower()).strip("_") or "element"
    if _row(field["id"]) not in ("", "0"):
        base += f"_row{_row(field['id'])}"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    return name


def pom_path(page: str) -> Path:
    return POM_DIR / f"{page}.json"


def load_pom(page: str) -> dict | None:
    p = pom_path(page)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save_pom(pom: dict) -> None:
    POM_DIR.mkdir(parents=True, exist_ok=True)
    pom_path(pom["page"]).write_text(json.dumps(pom, indent=2), encoding="utf-8")


def capture(image: int, pages: list[str] | None = None) -> dict:
    """Build the POM for pages that don't have one yet; for existing POMs only ADD new elements.
    Existing element ids are never changed here — only an approved proposal changes them."""
    summary = {}
    with Browser() as b:
        for page in pages or list(_pages()):
            fields = b.read_fields(page_url(page, image))
            pom = load_pom(page) or {"page": page, "created_image": image, "elements": {}}
            known_ids = {e["id"] for e in pom["elements"].values()}
            added = 0
            for f in fields:
                if f["id"] in known_ids:
                    continue
                name = _element_name(f, set(pom["elements"]))
                pom["elements"][name] = {**f, "row": _row(f["id"]), "verified_image": image, "verified_at": _now()}
                added += 1
            pom["captured_image"], pom["captured_at"] = image, _now()
            save_pom(pom)
            summary[page] = {"elements": len(pom["elements"]), "added": added}
    return summary


def find_in_pom(fid: str) -> tuple[str, str, dict] | tuple[None, None, None]:
    if not POM_DIR.is_dir():
        return None, None, None
    for f in sorted(POM_DIR.glob("*.json")):
        pom = json.loads(f.read_text(encoding="utf-8"))
        for name, el in pom["elements"].items():
            if el["id"] == fid:
                return pom["page"], name, el
    return None, None, None


# ── matching ─────────────────────────────────────────────────────────────────
def score(old: dict, old_id: str, cand: dict) -> float:
    if _row(cand["id"]) != _row(old_id):
        return 0.0
    if cand["tag"] != old["tag"] or (old.get("type") and cand.get("type") != old["type"]):
        return 0.0
    label = 1.0 if old["label"] and cand["label"].lower() == old["label"].lower() else _sim(cand["label"], old["label"])
    return round(0.50 * label + 0.30 * _sim(_stem(cand["id"]), _stem(old_id))
                 + 0.10 * _sim(_stem(cand["name"]), _stem(old.get("name", "")))
                 + 0.10 * _sim(cand["title"], old.get("title", "")), 3)


def match(old_id: str, old: dict, fields: list[dict], pom_ids: set) -> dict:
    if old_id in {f["id"] for f in fields}:
        return {"status": "still_present", "reason": "The id is still on the page — not a rename. Check the test step."}
    # ignore fields that already belong to another POM element (they are not the renamed one)
    ranked = sorted(((score(old, old_id, f), f) for f in fields if f["id"] not in pom_ids),
                    key=lambda x: x[0], reverse=True)
    candidates = [{"id": f["id"], "label": f["label"], "score": s} for s, f in ranked[:3]]
    if not ranked or ranked[0][0] < config.SELF_HEAL_MIN_SCORE:
        return {"status": "not_found", "candidates": candidates,
                "reason": "No confident match on the page — probably removed. Needs investigation."}
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    if ranked[0][0] - second < config.SELF_HEAL_MARGIN:
        return {"status": "ambiguous", "candidates": candidates,
                "reason": f"Two fields match almost equally ({ranked[0][0]} vs {second}). Needs investigation."}
    best = ranked[0][1]
    return {"status": "match", "new_id": best["id"], "new_label": best["label"], "score": ranked[0][0],
            "candidates": candidates}


# ── proposals (human in the loop) ────────────────────────────────────────────
def _proposal(row) -> dict:
    d = dict(row)
    for k in ("candidates", "scripts", "applied_files"):
        d[k] = json.loads(d[k]) if d.get(k) else []
    return d


def list_proposals(status: str | None = None, limit: int = 200) -> list[dict]:
    with store.connect() as conn:
        q, args = "SELECT * FROM heal_proposals", []
        if status:
            q, args = q + " WHERE status = ?", [status]
        rows = conn.execute(q + " ORDER BY id DESC LIMIT ?", args + [limit]).fetchall()
    return [_proposal(r) for r in rows]


def get_proposal(pid: int) -> dict | None:
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM heal_proposals WHERE id = ?", (pid,)).fetchone()
    return _proposal(row) if row else None


def propose(old_ids: list[str], image: int | None, event: str = "", progress=lambda m: None) -> list[dict]:
    """For each id: scrape its page and create a PENDING proposal. Changes nothing."""
    if image is None:
        return [{"old_id": i, "status": "skipped", "reason": "No image number in the event name."} for i in old_ids]
    results, fields_by_page, browser = [], {}, None
    try:
        for old_id in dict.fromkeys(old_ids):
            with store.connect() as conn:
                # pending/approved: don't propose twice. rejected: a person already said no for this image.
                existing = conn.execute(
                    "SELECT * FROM heal_proposals WHERE old_id = ? AND (status IN ('pending','approved') "
                    "OR (status = 'rejected' AND image = ?)) ORDER BY id DESC LIMIT 1", (old_id, image)).fetchone()
            if existing:
                e = _proposal(existing)
                reason = (f"Proposal #{e['id']} was rejected by {e['decided_by']}"
                          + (f": {e['note']}" if e.get("note") else "") + " — needs investigation."
                          if e["status"] == "rejected" else f"Proposal #{e['id']} is {e['status']}.")
                results.append({"old_id": old_id, "status": f"already_{e['status']}", "proposal_id": e["id"],
                                "page": e["page"], "element": e["element"], "new_id": e["new_id"], "score": e["score"],
                                "reason": reason})
                continue
            page, element, old = find_in_pom(old_id)
            if not page:
                results.append({"old_id": old_id, "status": "not_in_pom",
                                "reason": "This id is not in the page object model. Run 'capture' for its page first."})
                continue
            url = page_url(page, image)
            if page not in fields_by_page:
                progress(f"Self-healing: re-scraping page {page} (PI{image}) with Playwright")
                browser = browser or Browser().__enter__()
                fields_by_page[page] = browser.read_fields(url)
            pom_ids = {e["id"] for n, e in load_pom(page)["elements"].items() if n != element}
            m = match(old_id, old, fields_by_page[page], pom_ids)
            res = {"old_id": old_id, "page": page, "element": element, "old_label": old["label"], **m}
            if m["status"] == "match":
                scripts = [p.name for p in scripts_with(old_id)]
                with store.connect() as conn:
                    cur = conn.execute(
                        "INSERT INTO heal_proposals (created_at, event, image, page, element, old_id, new_id, "
                        "old_label, new_label, score, candidates, scripts, status) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'pending')",
                        (_now(), event, image, page, element, old_id, m["new_id"], old["label"], m["new_label"],
                         m["score"], json.dumps(m["candidates"]), json.dumps(scripts)))
                    res.update(status="proposed", proposal_id=cur.lastrowid, scripts=scripts,
                               reason="Waiting for review — nothing changed yet.")
            results.append(res)
    except Exception as e:  # noqa: BLE001 — must never break the triage
        results.append({"old_id": "*", "status": "error", "reason": f"{type(e).__name__}: {e}"})
    finally:
        if browser:
            browser.__exit__(None, None, None)
    return results


# ── applying an APPROVED change ──────────────────────────────────────────────
def _apply_to_ptf_target(p: dict, by: str) -> list[dict]:
    """PTF target adapter. Built: exported PTF script files (with backups) + approved_changes.csv.
    Replace this function to plug in your team's PTF import process."""
    pat = _id_pattern(p["old_id"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    changed = []
    for f in scripts_with(p["old_id"]):
        text = f.read_text(encoding="utf-8")
        new_text, n = pat.subn(p["new_id"], text)
        if not n:
            continue
        rel = f.relative_to(config.SELF_HEAL_SCRIPTS_DIR)
        backup = BACKUP_DIR / f"proposal{p['id']}_{stamp}" / rel
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, backup)
        f.write_text(new_text, encoding="utf-8")
        changed.append({"file": f.name, "replacements": n, "backup": str(backup)})
    new_file = not CHANGE_LIST.exists()
    with CHANGE_LIST.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new_file:
            w.writerow(["approved_at", "approved_by", "proposal", "image", "page", "element",
                        "old_id", "new_id", "label", "files_updated"])
        w.writerow([_now(), by, p["id"], p["image"], p["page"], p["element"], p["old_id"], p["new_id"],
                    p["new_label"], "; ".join(f"{c['file']} ({c['replacements']})" for c in changed)])
    return changed


def decide(pid: int, approve: bool, by: str, note: str = "") -> dict:
    by = (by or "").strip()
    if not by:
        raise ValueError("Enter your name to approve or reject.")
    p = get_proposal(pid)
    if not p:
        raise LookupError(f"Proposal {pid} not found.")
    if p["status"] != "pending":
        raise ValueError(f"Proposal {pid} is already {p['status']}.")
    applied, status = [], "rejected"
    if approve:
        pom = load_pom(p["page"])
        el = pom["elements"][p["element"]]
        el.update(id=p["new_id"], label=p["new_label"] or el["label"], verified_image=p["image"],
                  verified_at=_now(), previous_id=p["old_id"])
        save_pom(pom)
        applied = _apply_to_ptf_target(p, by)
        status = "approved"
    with store.connect() as conn:
        conn.execute("UPDATE heal_proposals SET status=?, decided_by=?, decided_at=?, note=?, applied_files=? "
                     "WHERE id=?", (status, by, _now(), note, json.dumps(applied), pid))
    return get_proposal(pid)


# ── CLI ──────────────────────────────────────────────────────────────────────
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Self-healing with a page object model and human review.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture", help="build/refresh the POM from the pages of an image")
    c.add_argument("--image", type=int, required=True)
    pr = sub.add_parser("propose", help="create pending proposals for old ids")
    pr.add_argument("--image", type=int, required=True)
    pr.add_argument("--id", action="append", required=True)
    ls = sub.add_parser("list", help="list proposals")
    ls.add_argument("--status", choices=["pending", "approved", "rejected"])
    for cmd in ("approve", "reject"):
        d = sub.add_parser(cmd)
        d.add_argument("proposal", type=int)
        d.add_argument("--by", required=True, help="your name")
        d.add_argument("--note", default="")
    a = p.parse_args(argv)
    if a.cmd == "capture":
        for page, s in capture(a.image).items():
            print(f"PI{a.image} {page}: {s['elements']} elements in POM ({s['added']} added)")
    elif a.cmd == "propose":
        for r in propose(a.id, a.image, progress=print):
            print(json.dumps(r, indent=2))
    elif a.cmd == "list":
        for r in list_proposals(a.status):
            print(f"#{r['id']:<4} {r['status']:9} {r['page']}.{r['element']}: {r['old_id']} -> {r['new_id']} "
                  f"(score {r['score']}) {r['decided_by'] or ''}")
    else:
        r = decide(a.proposal, a.cmd == "approve", a.by, a.note)
        print(json.dumps(r, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
