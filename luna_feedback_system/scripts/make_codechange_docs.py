"""
Generate realistic SAMPLE code change documents (all fictional) for image 56:
  triage_data/bugs/pi56/<product>/<bug>/codechange.doc

Each document follows a typical structure:
  header · problem · root cause · solution · objects changed · code changes (before/after)
  · setup/data changes · unit testing · impact · migration

Includes decoy bugs that share words or objects with the failures but are NOT the cause,
so the suspect ranking can be tested.

Run:  python scripts/make_codechange_docs.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from triage import config  # noqa: E402

IMAGE = 56
DEV = {"india": "R. Iyer", "canada": "M. Tremblay", "spain": "L. García", "australia": "K. Walsh", "mys": "N. Aziz"}


def bug(product, number, title, severity, problem, root_cause, solution, objects, code, setup, tests, impact):
    return dict(product=product, number=number, title=title, severity=severity, problem=problem,
                root_cause=root_cause, solution=solution, objects=objects, code=code, setup=setup,
                tests=tests, impact=impact)


BUGS = [
    # ─────────────────────────── GLOBAL PAYROLL INDIA ───────────────────────────
    bug("global payroll india", "2331234",
        "Form 24Q: TDS not adjusted for previous-employer tax of mid-year joiners", "High",
        "For employees who join mid-year, TDS is calculated without considering tax already deducted by "
        "the previous employer. This over-deducts TDS in the first months after joining.",
        "Formula GPIN_TDS_RULE used only GPIN_TDS_BASE and had no input for previous-employer tax.",
        "Introduced variable TDS_ADJ_AMT, resolved by a new section GPIN_TDS_ADJ_SEC from the previous "
        "employment record (GPIN_PREV_EMP). GPIN_TDS_RULE now subtracts TDS_ADJ_AMT.",
        [("Formula", "GPIN_TDS_RULE", "Modified", "Subtracts TDS_ADJ_AMT"),
         ("Variable", "TDS_ADJ_AMT", "New", "Previous-employer tax adjustment, decimal"),
         ("Section", "GPIN_TDS_ADJ_SEC", "New", "Resolves TDS_ADJ_AMT from GPIN_PREV_EMP"),
         ("Process List", "GPIN_REG_PL", "Modified", "GPIN_TDS_ADJ_SEC added before section TDS_CALC"),
         ("Record", "GPIN_PREV_EMP", "Modified", "Field PREV_TDS_AMT added")],
        [("GP Formula GPIN_TDS_RULE — before",
          "GPIN_TDS_RULE = GPIN_TDS_BASE * GPIN_TDS_RATE"),
         ("GP Formula GPIN_TDS_RULE — after",
          "GPIN_TDS_RULE = (GPIN_TDS_BASE * GPIN_TDS_RATE) - TDS_ADJ_AMT\n"
          "IF GPIN_TDS_RULE < 0 THEN GPIN_TDS_RULE = 0 END-IF"),
         ("Process List GPIN_REG_PL — sequence after change",
          "10  GPIN_EARN_SEC\n20  GPIN_DED_SEC\n25  GPIN_TDS_ADJ_SEC     <-- new\n30  TDS_CALC\n40  GPIN_NET_SEC")],
        "DMS script UPG2331234.dms adds field PREV_TDS_AMT to GPIN_PREV_EMP (default 0).",
        ["Regular payroll for mid-year joiner: TDS reduced by previous-employer tax — PASS",
         "Regular payroll for existing employee: TDS unchanged — PASS"],
        "Affects regular payroll TDS for India. Process lists updated: GPIN_REG_PL."),

    bug("global payroll india", "2331301", "Professional tax slabs for Karnataka 2026", "Medium",
        "Professional tax uses the 2025 slab for Karnataka.",
        "Bracket GPIN_PTAX_KA_BRK not updated for the 2026 notification.",
        "Updated bracket rows and effective date.",
        [("Bracket", "GPIN_PTAX_KA_BRK", "Modified", "New slab rows effective 2026-04-01")],
        [("Bracket GPIN_PTAX_KA_BRK — after",
          "Gross from     Gross to     PT amount\n0              24999        0\n25000          999999999    200")],
        "None.", ["Payroll for Karnataka employee with gross 30000: PT 200 — PASS"],
        "Karnataka employees only."),

    bug("global payroll india", "2330987", "Payslip label correction", "Low",
        "Payslip shows 'Tax Deducted' instead of 'TDS Deducted'.",
        "Static label on page GPIN_PSLP_PG.",
        "Changed label text; PeopleCode sets the label for the self-service payslip.",
        [("Page", "GPIN_PSLP_PG", "Modified", "Label text"),
         ("PeopleCode", "GPIN_PSLP_PG.Activate", "Modified", "Sets label for self-service")],
        [("PeopleCode GPIN_PSLP_PG.Activate — after",
          "GetPageField(Page.GPIN_PSLP_PG, \"TDS_LBL\").Label = MsgGetText(17000, 112, \"TDS Deducted\");")],
        "Message catalog entry 17000/112 added.", ["Payslip shows 'TDS Deducted' — PASS"],
        "Display only. No calculation impact."),

    bug("global payroll india", "2331410", "LWF deduction rounding", "Low",
        "Labour welfare fund deduction shows paise.",
        "Rounding rule on deduction GPIN_LWF_DED was truncate.",
        "Rounding changed to nearest rupee.",
        [("Deduction", "GPIN_LWF_DED", "Modified", "Rounding: nearest 1.00")],
        [("Deduction GPIN_LWF_DED — rounding", "Before: Truncate 0.01\nAfter:  Round 1.00")],
        "None.", ["LWF 12.50 rounds to 13 — PASS"], "LWF only."),

    # decoy: touches the GPPDPRUN engine (appears in every instance log header), but only for performance
    bug("global payroll india", "2331577", "GPPDPRUN performance: larger payee buffer for India batches", "Medium",
        "Large India payroll batches run slowly in the calculation phase of GPPDPRUN.",
        "Payee array buffer in COBOL program GPPDPDM1 was sized for 500 payees per chunk.",
        "Increased the buffer to 2000 payees per chunk. No change to calculation logic.",
        [("COBOL", "GPPDPDM1", "Modified", "PAYEE-BUF-MAX 500 -> 2000"),
         ("COBOL", "GPPDPRUN", "Recompiled", "No source change")],
        [("COBOL GPPDPDM1 — before", "       01  PAYEE-BUF-MAX       PIC 9(4) VALUE 500."),
         ("COBOL GPPDPDM1 — after", "       01  PAYEE-BUF-MAX       PIC 9(4) VALUE 2000.")],
        "None.", ["GPPDPRUN for 10,000 payees: runtime 41 min -> 18 min, results identical — PASS"],
        "Performance only. Calculation results unchanged."),

    bug("global payroll india", "2331502", "Form 16 Part B: missing HRA exemption line", "Medium",
        "Form 16 Part B does not print the HRA exemption line.",
        "SQR GPINF16 skipped the HRA row when the exemption equals the claimed amount.",
        "Corrected the condition in procedure Print-Exemptions.",
        [("SQR", "GPINF16", "Modified", "Procedure Print-Exemptions")],
        [("SQR GPINF16 — Print-Exemptions, after",
          "begin-procedure Print-Exemptions\n  if #hra_exempt > 0\n    print 'HRA Exemption u/s 10(13A)' (+1, 5)\n"
          "    print #hra_exempt (0, 60) edit 999,999,999.99\n  end-if\nend-procedure")],
        "None.", ["Form 16 prints HRA line — PASS"], "Form 16 report only."),

    # ─────────────────────────── GLOBAL PAYROLL CANADA ──────────────────────────
    bug("global payroll canada", "2332001", "Proration for new hires uses hire date variable", "High",
        "New hires in the middle of a pay period are paid for the full period.",
        "Proration formula GPCA_PRORATE read the hire date from job data, which is not segmented correctly.",
        "GPCA_PRORATE now uses a new date variable GPCA_HIRE_DT_VAR, set by section GPCA_HIRE_SEC.",
        [("Formula", "GPCA_PRORATE", "Modified", "Uses GPCA_HIRE_DT_VAR"),
         ("Variable", "GPCA_HIRE_DT_VAR", "New", "Hire date for the current period"),
         ("Section", "GPCA_HIRE_SEC", "New", "Sets GPCA_HIRE_DT_VAR")],
        [("GP Formula GPCA_PRORATE — after",
          "GPCA_PRORATE = DAYS(GPCA_HIRE_DT_VAR, PRD_END_DT) / PRD_DAYS"),
         ("Section GPCA_HIRE_SEC — logic",
          "IF ACTION = 'HIR' AND ACTION_DT BETWEEN PRD_BGN_DT AND PRD_END_DT\n"
          "   THEN GPCA_HIRE_DT_VAR = ACTION_DT\nEND-IF")],
        "None.", ["New hire on day 10 of a 30-day period: 70% paid — PASS"],
        "Only payees hired in the current period are prorated."),

    bug("global payroll canada", "2332050", "T4 XML schema 2026", "Medium",
        "T4 XML is rejected by CRA validation for 2026.",
        "SQR GPCAT4XM writes the 2025 schema version.",
        "Updated schema version and new box 45 element.",
        [("SQR", "GPCAT4XM", "Modified", "Write-T4-Header, Write-Box-45")],
        [("SQR GPCAT4XM — Write-T4-Header, after",
          "begin-procedure Write-T4-Header\n  let $schema = 'T4-2026'\n  write 1 from '<T619 version=\"' $schema '\">'\nend-procedure")],
        "None.", ["T4 XML passes CRA validator — PASS"], "Year-end T4 only."),

    bug("global payroll canada", "2332077", "CPP and CPP2 rates 2026", "High",
        "CPP contributions use 2025 rates.", "Bracket GPCA_CPP_RATE not updated.",
        "2026 rates and maximum pensionable earnings.",
        [("Bracket", "GPCA_CPP_RATE", "Modified", "2026 values")],
        [("Bracket GPCA_CPP_RATE — after", "CPP rate 5.95%  YMPE 71,300\nCPP2 rate 4.00% YAMPE 81,200")],
        "None.", ["CPP for gross 5,000: 297.50 — PASS"], "All Canada payees."),

    # decoy: mentions proration and new hires, but in retro, not in the regular calculation
    bug("global payroll canada", "2332110", "Retro: new hire proration not reversed on cancel", "Medium",
        "When a retro hire action is cancelled, prorated earnings are not reversed.",
        "App Engine GPCA_RETRO did not trigger retro for cancelled HIR actions.",
        "Added a step to GPCA_RETRO to create triggers for cancelled hire actions.",
        [("App Engine", "GPCA_RETRO", "Modified", "New step CANCHIR in section MAIN"),
         ("SQL", "GPCA_RETRO_CANCHIR_SEL", "New", "Selects cancelled hire actions")],
        [("SQL GPCA_RETRO_CANCHIR_SEL",
          "SELECT EMPLID, EMPL_RCD, EFFDT FROM PS_JOB\n WHERE ACTION = 'HIR' AND HR_STATUS = 'I'\n"
          "   AND EFFDT >= %Bind(GPCA_RETRO_AET.PRD_BGN_DT)")],
        "None.", ["Cancel retro hire: earnings reversed — PASS"], "Retro processing only."),

    # ─────────────────────────── GLOBAL PAYROLL SPAIN ───────────────────────────
    bug("global payroll spain", "2333100", "Social security contribution rate 2026", "High",
        "Employee social security contribution uses the 2025 rate.", "Bracket GP_ESP_SS_RATE not updated.",
        "Rate changed from 4.70 to 4.85 effective 2026-01-01.",
        [("Bracket", "GP_ESP_SS_RATE", "Modified", "Rate 4.70 -> 4.85")],
        [("Bracket GP_ESP_SS_RATE — after", "Effective 2026-01-01  Employee rate 4.85")],
        "None.", ["SS contribution for base 2,000: 97.00 — PASS"], "All Spain payees."),

    bug("global payroll spain", "2333150", "SEPA payment file: BIC optional", "Medium",
        "SEPA file is rejected when the bank BIC is blank.",
        "PeopleCode in GPES_SEPA_FILE always wrote the BIC tag.",
        "Write the BIC tag only when it has a value.",
        [("PeopleCode", "GPES_SEPA_FILE.MAIN.OnExecute", "Modified", "Optional BIC")],
        [("PeopleCode GPES_SEPA_FILE.MAIN.OnExecute — after",
          "If All(&rsBank(&i).GetRecord(Record.GPES_BANK).BIC.Value) Then\n"
          "   &file.WriteLine(\"<BIC>\" | &rsBank(&i).GetRecord(Record.GPES_BANK).BIC.Value | \"</BIC>\");\nEnd-If;")],
        "None.", ["SEPA file without BIC accepted by bank validator — PASS"], "Payment file only."),

    # ─────────────────────────── GLOBAL PAYROLL AUSTRALIA ───────────────────────
    bug("global payroll australia", "2334200", "STP phase 2 income types", "High",
        "STP phase 2 submissions miss the income type field.", "App Engine GPAU_STP_PHASE2 lacked step INCTYPE.",
        "Added step INCTYPE.",
        [("App Engine", "GPAU_STP_PHASE2", "Modified", "New step INCTYPE")],
        [("App Engine GPAU_STP_PHASE2 — step INCTYPE SQL",
          "UPDATE PS_GPAU_STP_EE SET INCOME_TYPE = 'SAW'\n WHERE INCOME_TYPE = ' ' AND PROCESS_INSTANCE = %ProcessInstance")],
        "None.", ["STP file contains income type SAW — PASS"], "STP reporting only."),

    bug("global payroll australia", "2334260", "PAYG withholding scale 2 update", "Medium",
        "PAYG withholding for scale 2 uses old coefficients.", "Bracket GPAU_PAYG_SC2 not updated.",
        "Updated coefficients.",
        [("Bracket", "GPAU_PAYG_SC2", "Modified", "2026 coefficients")],
        [("Bracket GPAU_PAYG_SC2 — after", "Weekly earnings < 361: a=0, b=0\n361-500: a=0.16, b=57.84")],
        "None.", ["PAYG for weekly 450: 14.16 — PASS"], "PAYG only."),

    # ─────────────────────────── GLOBAL PAYROLL MYS ─────────────────────────────
    bug("global payroll mys", "2335300", "Zakat deduction capped at PCB", "Medium",
        "Zakat deduction can exceed the PCB amount.", "Formula GPMY_ZAKAT_CALC had no cap.",
        "Cap Zakat at the PCB amount.",
        [("Formula", "GPMY_ZAKAT_CALC", "Modified", "MIN(ZAKAT_AMT, GPMY_PCB_AMT)")],
        [("GP Formula GPMY_ZAKAT_CALC — after", "GPMY_ZAKAT_CALC = MIN(ZAKAT_AMT, GPMY_PCB_AMT)")],
        "None.", ["Zakat 300, PCB 250: deduction 250 — PASS"], "Zakat payees only."),

    bug("global payroll mys", "2335340", "EA form: EPF employee share", "Low",
        "EA form shows total EPF instead of the employee share.", "SQR GPMYEA reads the wrong accumulator.",
        "Use accumulator GPMY_EPF_EE_YTD.",
        [("SQR", "GPMYEA", "Modified", "Procedure Get-EPF"), ("Accumulator", "GPMY_EPF_EE_YTD", "Referenced", "")],
        [("SQR GPMYEA — Get-EPF, after",
          "begin-select\nCALC_RSLT_VAL  &epf_ee\n  from PS_GP_RSLT_ACUM\n where PIN_NUM = $pin_epf_ee_ytd\nend-select")],
        "None.", ["EA form EPF equals employee share — PASS"], "EA form only."),
]


def write_docx(b: dict, path: Path, image: int = IMAGE):
    from docx import Document
    from docx.shared import Pt

    d = Document()
    d.add_heading(f"Code Change Document — Bug {b['number']}", 0)
    meta = d.add_table(rows=0, cols=2)
    meta.style = "Light Grid Accent 1"
    country = b["product"].split()[-1]
    for k, v in [("Bug Number", b["number"]), ("Title", b["title"]), ("Product", b["product"].title()),
                 ("Fix By", f"Image {image}"), ("Severity", b["severity"]),
                 ("Developer", DEV.get(country, "Dev")), ("Reviewer", "QA Lead"),
                 ("Project", f"PRJ{b['number']}")]:
        cells = meta.add_row().cells
        cells[0].text, cells[1].text = k, v

    for heading, body in [("1. Problem Description", b["problem"]), ("2. Root Cause", b["root_cause"]),
                          ("3. Solution", b["solution"])]:
        d.add_heading(heading, 1)
        d.add_paragraph(body)

    d.add_heading("4. Objects Changed", 1)
    t = d.add_table(rows=1, cols=4)
    t.style = "Light Grid Accent 1"
    for c, h in zip(t.rows[0].cells, ["Object Type", "Object Name", "Change", "Description"]):
        c.text = h
    for row in b["objects"]:
        for c, v in zip(t.add_row().cells, row):
            c.text = v

    d.add_heading("5. Code Changes", 1)
    for caption, code in b["code"]:
        d.add_paragraph(caption).runs[0].bold = True
        p = d.add_paragraph()
        run = p.add_run(code)
        run.font.name = "Consolas"
        run.font.size = Pt(9)

    d.add_heading("6. Setup / Data Changes", 1)
    d.add_paragraph(b["setup"])
    d.add_heading("7. Unit Testing", 1)
    for test in b["tests"]:
        d.add_paragraph(test, style="List Bullet")
    d.add_heading("8. Impact", 1)
    d.add_paragraph(b["impact"])
    d.add_heading("9. Migration", 1)
    d.add_paragraph(f"Migrate project PRJ{b['number']} with Application Designer. Run DMS scripts listed in section 6.")
    d.save(path)


def to_doc(paths: list[Path]) -> bool:
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return False
    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        for p in paths:
            doc = word.Documents.Open(str(p.resolve()), ReadOnly=True, AddToRecentFiles=False)
            doc.SaveAs2(str(p.with_suffix(".doc").resolve()), FileFormat=0)  # .doc
            doc.Close(False)
            p.unlink()
    finally:
        word.Quit()
        pythoncom.CoUninitialize()
    return True


if __name__ == "__main__":
    root = config.BUGS_ROOT / f"pi{IMAGE}"
    made = []
    for b in BUGS:
        folder = root / b["product"] / b["number"]
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("codechange.*"):
            old.unlink()
        path = folder / "codechange.docx"
        write_docx(b, path)
        made.append(path)
    as_doc = to_doc(made)
    print(f"{len(made)} code change documents ({'.doc' if as_doc else '.docx'}) under {root}")
    for b in BUGS:
        print(f"  {b['product']:26} {b['number']}  {b['title']}")
