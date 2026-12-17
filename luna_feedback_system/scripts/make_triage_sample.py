"""
Generate realistic SAMPLE data for the triage prototype (all fictional):
  triage_data/rules.xlsx                                   rules sheet (from the QA classification table)
  triage_data/sample_events/R1_PI56_210626.xlsx            10,000 failed test rows, real column layout
  triage_data/bugs/pi56/<product>/<bug>/codechange.doc     code change documents (Word .doc)
  triage_data/instance_logs/<database>/<product>.log       GPPDRun instance logs

Run:  python scripts/make_triage_sample.py
"""

import random
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from triage import config  # noqa: E402

random.seed(42)
DATA = config.DATA_DIR
EVENT = "R1_PI56_210626"

# ── rules sheet ──────────────────────────────────────────────────────────────
RULES = [
    # Classification, Error message (pattern), Match type, Group by, Action for agent, Suggested action
    ("Application issue", "GPPDRun runs to no success", "contains", "product",
     "Raise 1 jira for all failures of the same product", "Review the error log of the instance and assign to dev"),
    ("Environment issue", r"HTTP 5\d\d", "regex", "database",
     "Raise a jira", "Environment issue"),
    ("Testware issue", "The compare failed", "contains", "test_set_name",
     "Raise a jira", "Need to review the actual and baseline for the files"),
    ("Testware issue", "Actual file not found", "contains", "test_set_name",
     "Raise a jira", "Need to review the actual and baseline for the files"),
    ("Testware issue", r"field\s+refer+ed\b.*does not exist", "regex", "test_set_name",
     "Raise a jira", "The testcase must be updated with updated field name"),
    ("Environment issue", "Testcase does not exist", "contains", "database",
     "Raise a jira", "Environment issue"),
    ("Testware issue", r"object not found|element not found", "regex", "test_set_name",
     "Raise a jira", "Field id changed on the page — self-healing proposes the new id"),
]

# ── products ─────────────────────────────────────────────────────────────────
PRODUCTS = {
    "Global Payroll Spain": {"sets": ["BAT_Spain", "Payroll_ESP"], "tester": ["Ashwin", "Meera"], "mgr": "Suresh"},
    "Global Payroll Canada": {"sets": ["BAT_Can", "T4_Can"], "tester": ["Sommy", "Rahul"], "mgr": "Sam"},
    "Global Payroll Australia": {"sets": ["Tax1_Aus", "BAT_Aus"], "tester": ["Vani"], "mgr": "Suresh"},
    "Global Payroll India": {"sets": ["Form24Q_Ind", "BAT_Ind"], "tester": ["Vincent", "Priya"], "mgr": "Sam"},
    "Global Payroll MYS": {"sets": ["BAT_MYS", "EA_MYS"], "tester": ["Simran"], "mgr": "Shelly"},
}
DESCRIPTIONS = {
    "BAT_Spain": ["Payroll Run April", "Validate SS contribution", "Run off-cycle payment"],
    "Payroll_ESP": ["Generate payslip", "Validate IRPF withholding"],
    "BAT_Can": ["Validate the results", "Run regular payroll", "Retro pay calculation"],
    "T4_Can": ["Verify the T4 Details", "Generate T4 XML"],
    "Tax1_Aus": ["Enter Tax Details", "Validate PAYG withholding"],
    "BAT_Aus": ["Run payroll for STP", "Validate super guarantee"],
    "Form24Q_Ind": ["Run the payroll after entering data", "Generate Form 24Q", "Validate TDS deduction"],
    "BAT_Ind": ["Run the payroll after entering data", "Validate professional tax"],
    "BAT_MYS": ["Enter the Zakat", "Run the payroll"],
    "EA_MYS": ["Generate EA form", "Validate EPF contribution"],
}
DBS = ["H920P40", "H920P41", "H920P42"]

# Stable test ids per test set
TEST_IDS = {s: random.sample(range(1000, 99999), 60) for p in PRODUCTS.values() for s in p["sets"]}


def row(product, error, db=None, test_set=None):
    p = PRODUCTS[product]
    ts = test_set or random.choice(p["sets"])
    return {
        "event name": EVENT,
        "error log": error,
        "product": product,
        "test set name": ts,
        "test id": random.choice(TEST_IDS[ts]),
        "testcase description": random.choice(DESCRIPTIONS[ts]),
        "Tester": random.choice(p["tester"]),
        "QA manager": p["mgr"],
        "Database": db or random.choice(DBS[:2]),
        "Date": "210626",
    }


def make_event():
    rows = []
    allp = list(PRODUCTS)
    # Environment: H920P42 outage → 503s across every product
    rows += [row(random.choice(allp), "HTTP 503 response", db="H920P42") for _ in range(1800)]
    rows += [row(random.choice(allp), "HTTP 503 response", db="H920P40") for _ in range(60)]
    rows += [row(random.choice(allp), "Testcase does not exist", db="H920P41") for _ in range(40)]
    # Application: GPPDRun failures for India (image 56 regression) and Canada
    rows += [row("Global Payroll India", "GPPDRun runs to no success",
                 test_set=random.choice(["Form24Q_Ind", "BAT_Ind"])) for _ in range(900)]
    rows += [row("Global Payroll Canada", "GPPDRun runs to no success", db="H920P40",
                 test_set="BAT_Can") for _ in range(300)]
    # Testware
    rows += [row(random.choice(allp), "The compare failed") for _ in range(4800)]
    rows += [row(random.choice(allp), "Actual file not found") for _ in range(1200)]
    field_msgs = ["The field refered does not exist", "The field referred 'PAY_AMT' does not exist",
                  "The field refered GPIN_EARN_CD does not exist"]
    rows += [row(random.choice(allp), random.choice(field_msgs)) for _ in range(800)]
    # Errors with no rule yet → Unclassified
    unknown = ["Timeout waiting for Process Scheduler", "ORA-01555: snapshot too old"]
    rows += [row(random.choice(allp), random.choice(unknown)) for _ in range(100)]
    random.shuffle(rows)

    out = DATA / "sample_events" / f"{EVENT}.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_excel(out, index=False)
    return out, len(rows)


# ── code change documents ────────────────────────────────────────────────────
BUGS = {
    "global payroll india": {
        "2331234": ("Form 24Q TDS adjustment for mid-year joiners",
                    "TDS for employees joining mid-year did not account for previous-employer tax. "
                    "Added adjustment variable TDS_ADJ_AMT and used it in the TDS formula.",
                    [("Formula", "GPIN_TDS_RULE", "Modified: now subtracts TDS_ADJ_AMT"),
                     ("Variable", "TDS_ADJ_AMT", "New variable, populated by section GPIN_TDS_ADJ_SEC"),
                     ("Section", "GPIN_TDS_ADJ_SEC", "New section"),
                     ("Process List", "GPIN_REG_PL", "Added section GPIN_TDS_ADJ_SEC before TDS_CALC")],
                    "GPIN_TDS_RULE = GPIN_TDS_BASE - TDS_ADJ_AMT\n"
                    "Section GPIN_TDS_ADJ_SEC resolves TDS_ADJ_AMT from previous employer data.\n"
                    "Note: section added to regular payroll process list GPIN_REG_PL."),
        "2331301": ("Professional tax slab update for Karnataka",
                    "Updated professional tax bracket for 2026 slabs.",
                    [("Bracket", "GPIN_PTAX_KA_BRK", "Updated slab values")],
                    "Bracket GPIN_PTAX_KA_BRK: new slab rows for gross above 25000."),
        "2330987": ("Payslip label correction",
                    "Corrected label text on the India payslip page.",
                    [("Page", "GPIN_PSLP_PG", "Label changed")],
                    "Label 'Tax Deducted' renamed to 'TDS Deducted'."),
        "2331410": ("LWF deduction rounding",
                    "Labour welfare fund deduction rounded to nearest rupee.",
                    [("Deduction", "GPIN_LWF_DED", "Rounding rule changed")],
                    "Rounding for GPIN_LWF_DED changed from truncate to round."),
    },
    "global payroll canada": {
        "2332001": ("Proration for new hires uses hire date variable",
                    "Proration formula now reads hire date from a new variable instead of job data.",
                    [("Formula", "GPCA_PRORATE", "Modified: uses GPCA_HIRE_DT_VAR"),
                     ("Variable", "GPCA_HIRE_DT_VAR", "New date variable, set by GPCA_HIRE_SEC")],
                    "GPCA_PRORATE = DAYS(GPCA_HIRE_DT_VAR, PRD_END) / PRD_DAYS\n"
                    "GPCA_HIRE_DT_VAR is set only for payees with an action of HIR in the current period."),
        "2332050": ("T4 XML schema update",
                    "SQR GPCAT4XM updated for the 2026 T4 XML schema.",
                    [("SQR", "GPCAT4XM", "Schema version updated")],
                    "Begin-Procedure Write-T4-Header updated to schema version 2026."),
        "2332077": ("CPP contribution rates 2026",
                    "Updated CPP and CPP2 rates and maximums.",
                    [("Bracket", "GPCA_CPP_RATE", "2026 rates")],
                    "GPCA_CPP_RATE: 5.95% / max pensionable earnings updated."),
    },
    "global payroll spain": {
        "2333100": ("Social security contribution rate 2026",
                    "Updated employee social security contribution rate.",
                    [("Bracket", "GP_ESP_SS_RATE", "Rate 4.70 → 4.85")],
                    "GP_ESP_SS_RATE updated for 2026."),
    },
    "global payroll australia": {
        "2334200": ("STP phase 2 disaggregation",
                    "Single Touch Payroll phase 2 fields.",
                    [("App Engine", "GPAU_STP_PHASE2", "New income type fields")],
                    "GPAU_STP_PHASE2 step INCTYPE added."),
    },
    "global payroll mys": {
        "2335300": ("Zakat calculation change",
                    "Zakat deduction now capped at PCB amount.",
                    [("Formula", "GPMY_ZAKAT_CALC", "Cap at PCB")],
                    "GPMY_ZAKAT_CALC = MIN(ZAKAT_AMT, GPMY_PCB_AMT)"),
    },
}


def make_bug_docs():
    from docx import Document

    made = []
    for product, bugs in BUGS.items():
        for bug, (title, desc, objects, code) in bugs.items():
            folder = config.BUGS_ROOT / "pi56" / product / bug
            folder.mkdir(parents=True, exist_ok=True)
            d = Document()
            d.add_heading(f"Code Change Document — Bug {bug}", 1)
            d.add_paragraph(f"Title: {title}")
            d.add_paragraph(f"Fix By: Image 56    Product: {product.title()}")
            d.add_heading("Description", 2)
            d.add_paragraph(desc)
            d.add_heading("Objects Changed", 2)
            t = d.add_table(rows=1, cols=3)
            for c, h in zip(t.rows[0].cells, ["Object Type", "Object Name", "Change"]):
                c.text = h
            for o in objects:
                cells = t.add_row().cells
                for c, v in zip(cells, o):
                    c.text = v
            d.add_heading("Code / Rule Changes", 2)
            d.add_paragraph(code)
            docx_path = folder / "codechange.docx"
            d.save(docx_path)
            made.append(docx_path)
    return made


def convert_to_doc(docx_paths):
    """Save each .docx as legacy Word .doc (matches the real shared folder), using Word."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        print("  pywin32 not available — keeping .docx files")
        return
    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        for p in docx_paths:
            doc = word.Documents.Open(str(p.resolve()), ReadOnly=True, AddToRecentFiles=False)
            doc.SaveAs2(str(p.with_suffix(".doc").resolve()), FileFormat=0)  # 0 = wdFormatDocument (.doc)
            doc.Close(False)
            p.unlink()
    finally:
        word.Quit()
        pythoncom.CoUninitialize()


# ── instance logs ────────────────────────────────────────────────────────────
LOGS = {
    ("H920P40", "Global Payroll India"): """\
PeopleSoft Global Payroll  GPPDPRUN  Process Instance 884512  Image 56
Run Control: F24Q_JUN  Calendar Group: IND_F24Q_2026M06  Process List: GPIN_F24Q_PL
Processing payee EMPLID=IN00417 Name: Arjun Mehta  PAN ABCDE1234F  Gross 85,400.00
Section TDS_CALC  Formula GPIN_TDS_RULE
ERROR: Element TDS_ADJ_AMT not resolved for payee EMPLID=IN00417 in formula GPIN_TDS_RULE
ERROR: Payee calculation aborted. Element resolution failure (GP error 2108)
Processing payee EMPLID=IN00418  Gross 92,150.00
ERROR: Element TDS_ADJ_AMT not resolved for payee EMPLID=IN00418 in formula GPIN_TDS_RULE
GPPDPRUN ended with status: No Success. 412 payees in error.
""",
    ("H920P41", "Global Payroll India"): """\
PeopleSoft Global Payroll  GPPDPRUN  Process Instance 77120  Image 56
Process List: GPIN_F24Q_PL
ERROR: Element TDS_ADJ_AMT not resolved for payee EMPLID=IN00902 in formula GPIN_TDS_RULE
GPPDPRUN ended with status: No Success. 388 payees in error.
""",
    ("H920P40", "Global Payroll Canada"): """\
PeopleSoft Global Payroll  GPPDPRUN  Process Instance 884530  Image 56
Process List: GPCA_REG_PL  Calendar Group: CAN_2026M06
Processing payee EMPLID=CA01177 Name: Emily Tran  SIN 123-456-789  Gross 6,250.00
Formula GPCA_PRORATE
ERROR: Variable GPCA_HIRE_DT_VAR has no value for payee EMPLID=CA01177 (no HIR action in period)
ERROR: Date arithmetic on null value in formula GPCA_PRORATE
GPPDPRUN ended with status: No Success. 300 payees in error.
""",
}


def make_instance_logs():
    for (db, product), text in LOGS.items():
        p = DATA / "instance_logs" / db / f"{product}.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def make_rules():
    cols = ["Classification", "Error message", "Match type", "Group by", "Action for agent", "Suggested action"]
    pd.DataFrame(RULES, columns=cols).to_excel(config.RULES_FILE, index=False)


if __name__ == "__main__":
    make_rules()
    print(f"rules        -> {config.RULES_FILE}")
    path, n = make_event()
    print(f"event        -> {path}  ({n} rows)")
    docs = make_bug_docs()
    convert_to_doc(docs)
    print(f"bug docs     -> {config.BUGS_ROOT / 'pi56'}  ({len(docs)} bugs)")
    make_instance_logs()
    print(f"instance logs-> {DATA / 'instance_logs'}")
