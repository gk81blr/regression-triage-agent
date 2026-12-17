"""
SAMPLE data for self-healing (all fictional):

  triage_data/selfheal/pages/pi55/<PAGE>.html   classic-PeopleSoft-style pages, image 55
  triage_data/selfheal/pages/pi56/<PAGE>.html   same pages in image 56, with renamed / removed fields
  triage_data/selfheal/pages.json               page name → URL ({image} and {pages_dir} are filled in)
  triage_data/selfheal/test_scripts/*.txt       PTF-style scripts that refer to field ids
  triage_data/sample_events/R1_PI56_150726_selfheal.xlsx   event with "field refered ... does not exist" failures

What changed between pi55 and pi56:
  GP_PIN page:        GP_PIN_PIN_NM$0          → GP_PIN_PIN_NAME$0        (renamed, same label)
  GP_PYE_OVRD page:   GP_PYE_OVRD_ERN_CD$0     → GP_PYE_OVRD_EARN_CD$0    (renamed, same label)
                      GP_PYE_OVRD_OLD_FLAG$0   → removed                   (must NOT be healed)

Run:  python scripts/make_selfheal_sample.py
Then: python -m triage.selfheal capture --image 55      (build the page object model from the old image)

Re-running this resets the sample scripts AND the sample page object model, so the demo can be repeated.
"""

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from triage import config  # noqa: E402

ROOT = config.SELF_HEAL_DIR
PAGES = ROOT / "pages"

# field: (id, label, tag, type)
FIELDS = {
    "GP_PIN": {
        55: [("GP_PIN_PIN_NUM$0", "PIN Number", "input", "text"),
             ("GP_PIN_PIN_NM$0", "Element Name", "input", "text"),
             ("GP_PIN_DESCR$0", "Description", "input", "text"),
             ("GP_PIN_PIN_TYPE$0", "Element Type", "select", "select-one"),
             ("#ICSave", "Save", "button", "button")],
        56: [("GP_PIN_PIN_NUM$0", "PIN Number", "input", "text"),
             ("GP_PIN_PIN_NAME$0", "Element Name", "input", "text"),      # renamed
             ("GP_PIN_DESCR$0", "Description", "input", "text"),
             ("GP_PIN_PIN_TYPE$0", "Element Type", "select", "select-one"),
             ("GP_PIN_PIN_CTRY$0", "Country", "input", "text"),           # new field
             ("#ICSave", "Save", "button", "button")],
    },
    "GP_PYE_OVRD": {
        55: [("GP_PYE_OVRD_EMPLID$0", "Payee ID", "input", "text"),
             ("GP_PYE_OVRD_ERN_CD$0", "Earnings Code", "input", "text"),
             ("GP_PYE_OVRD_AMOUNT$0", "Amount", "input", "text"),
             ("GP_PYE_OVRD_OLD_FLAG$0", "Active", "input", "checkbox"),
             ("#ICSave", "Save", "button", "button")],
        56: [("GP_PYE_OVRD_EMPLID$0", "Payee ID", "input", "text"),
             ("GP_PYE_OVRD_EARN_CD$0", "Earnings Code", "input", "text"),  # renamed
             ("GP_PYE_OVRD_AMOUNT$0", "Amount", "input", "text"),
             # OLD_FLAG removed in image 56
             ("#ICSave", "Save", "button", "button")],
    },
}
TITLES = {"GP_PIN": "Elements", "GP_PYE_OVRD": "Payee Overrides"}


def field_html(fid, label, tag, typ):
    if tag == "button":
        return f'<tr><td></td><td><input type="button" id="{fid}" name="{fid}" value="{label}" class="PSPUSHBUTTON"></td></tr>'
    if tag == "select":
        ctl = f'<select id="{fid}" name="{fid}" class="PSDROPDOWNLIST"><option>Earnings</option><option>Deduction</option></select>'
    elif typ == "checkbox":
        ctl = f'<input type="checkbox" id="{fid}" name="{fid}" class="PSCHECKBOX">'
    else:
        ctl = f'<input type="text" id="{fid}" name="{fid}" class="PSEDITBOX" maxlength="30">'
    return (f'<tr><td class="PSFIELDLABEL"><label for="{fid}">{label}:</label></td>'
            f'<td>{ctl}</td></tr>')


def make_pages():
    for page, versions in FIELDS.items():
        for image, fields in versions.items():
            d = PAGES / f"pi{image}"
            d.mkdir(parents=True, exist_ok=True)
            rows = "\n".join(field_html(*f) for f in fields)
            (d / f"{page}_content.html").write_text(
                f"<!doctype html><html><head><title>{TITLES[page]}</title></head><body class='PSPAGE'>"
                f"<form name='win0' method='post'><h3 class='PAPAGETITLE'>{TITLES[page]}</h3>"
                f"<table class='PSPAGECONTAINER'>{rows}</table></form></body></html>", encoding="utf-8")
            # Outer portal page with the TargetContent iframe, like classic PeopleSoft
            (d / f"{page}.html").write_text(
                f"<!doctype html><html><head><title>{TITLES[page]} (PI{image})</title></head><body>"
                f"<div id='pthdr2container'>PeopleSoft HCM — image {image}</div>"
                f"<iframe name='TargetContent' id='ptifrmtgtframe' src='{page}_content.html' "
                f"style='width:100%;height:600px;border:0'></iframe></body></html>", encoding="utf-8")


SCRIPTS = {
    "12323_element_setup.txt": ("12323", "GP_PIN", [
        "Set id=GP_PIN_PIN_NUM$0 value='50001'",
        "Set id=GP_PIN_PIN_NM$0 value='BASIC'",
        "Verify id=GP_PIN_PIN_NM$0 equals 'BASIC'",
        "Click id=#ICSave"]),
    "12331_element_copy.txt": ("12331", "GP_PIN", [
        "Set id=GP_PIN_PIN_NM$0 value='BASIC_COPY'",
        "Set id=GP_PIN_DESCR$0 value='Copy of basic pay'",
        "Click id=#ICSave"]),
    "3422_payee_override.txt": ("3422", "GP_PYE_OVRD", [
        "Set id=GP_PYE_OVRD_EMPLID$0 value='KU0042'",
        "Set id=GP_PYE_OVRD_ERN_CD$0 value='BONUS'",
        "Set id=GP_PYE_OVRD_AMOUNT$0 value='1000'",
        "Click id=#ICSave"]),
    "34244_override_flag.txt": ("34244", "GP_PYE_OVRD", [
        "Set id=GP_PYE_OVRD_ERN_CD$0 value='BONUS'",
        "Check id=GP_PYE_OVRD_OLD_FLAG$0",
        "Click id=#ICSave"]),
}


def make_scripts():
    d = config.SELF_HEAL_SCRIPTS_DIR
    d.mkdir(parents=True, exist_ok=True)
    for name, (test_id, page, steps) in SCRIPTS.items():
        body = [f"TEST: {test_id}", f"PAGE: {page}", ""] + [f"STEP {10 * (i + 1)}  {s}" for i, s in enumerate(steps)]
        (d / name).write_text("\n".join(body) + "\n", encoding="utf-8")


def make_pages_config():
    cfg = {"pages": {p: "file:///{pages_dir}/pi{image}/" + p + ".html" for p in FIELDS},
           "_note": "Real PeopleSoft: e.g. https://<host>/psc/ps/EMPLOYEE/HRMS/c/<MENU>.<COMPONENT>.GBL "
                    "(one URL per image environment). {image} and {pages_dir} are filled in automatically."}
    config.SELF_HEAL_PAGES_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def make_event():
    rows = []
    base = {"event name": "R1_PI56_150726", "product": "Global Payroll India", "QA manager": "Sam",
            "Database": "H920P40", "Date": "150726"}
    for test_id, ts, err, desc, tester in [
        ("12323", "BAT_Ind", "The field refered GP_PIN_PIN_NM$0 does not exist", "Set up earnings element", "Vincent"),
        ("12331", "BAT_Ind", "The field refered GP_PIN_PIN_NM$0 does not exist", "Copy earnings element", "Vincent"),
        ("3422", "BAT_Ind", "Object not found: id=GP_PYE_OVRD_ERN_CD$0", "Enter payee override", "Priya"),
        ("34244", "BAT_Ind", "The field refered GP_PYE_OVRD_OLD_FLAG$0 does not exist", "Flag payee override", "Priya"),
    ]:
        rows.append({**base, "error log": err, "test set name": ts, "test id": test_id,
                     "testcase description": desc, "Tester": tester})
    out = config.DATA_DIR / "sample_events" / "R1_PI56_150726_selfheal.xlsx"
    pd.DataFrame(rows)[["event name", "error log", "product", "test set name", "test id",
                        "testcase description", "Tester", "QA manager", "Database", "Date"]].to_excel(out, index=False)
    return out


def reset_demo_state():
    """Remove the sample POM, backups, change list and old snapshots so the demo starts clean.
    Pending/decided proposals for the sample pages are removed from the database too."""
    import shutil
    for name in ("pom", "backups", "snapshots"):
        shutil.rmtree(ROOT / name, ignore_errors=True)
    for name in ("approved_changes.csv", "changes.jsonl"):
        (ROOT / name).unlink(missing_ok=True)
    from triage import store
    with store.connect() as conn:
        conn.execute("DELETE FROM heal_proposals WHERE page IN (%s)" % ",".join("?" * len(FIELDS)), list(FIELDS))


if __name__ == "__main__":
    reset_demo_state()
    make_pages()
    make_scripts()
    make_pages_config()
    ev = make_event()
    print(f"pages   -> {PAGES}")
    print(f"scripts -> {config.SELF_HEAL_SCRIPTS_DIR}")
    print(f"config  -> {config.SELF_HEAL_PAGES_FILE}")
    print(f"event   -> {ev}")
