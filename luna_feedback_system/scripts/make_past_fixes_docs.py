"""
Generate SAMPLE code change documents for an OLDER image (pi55), all fictional.
They act as "similar past fixes" for the vector search: some describe problems like the
current pi56 failures, but with different object names and wording.

Run:  python scripts/make_past_fixes_docs.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from make_codechange_docs import bug, to_doc, write_docx  # noqa: E402
from triage import config  # noqa: E402

IMAGE = 55

PAST = [
    # Similar to the pi56 India failure, different objects and words
    bug("global payroll india", "2298811",
        "Off-cycle payroll ends with No Success after new HRA variable", "High",
        "After applying the HRA exemption change, off-cycle payroll runs ended with status No Success. "
        "The calculation log reported that a variable could not be resolved for every payee.",
        "The new section GPIN_HRA_SEC that populates variable GPIN_HRA_VAR was added only to the regular "
        "process list. The off-cycle process list GPIN_OFF_PL never ran the section, so the formula that "
        "uses the variable failed to resolve.",
        "Added GPIN_HRA_SEC to GPIN_OFF_PL before the earnings section. Also gave GPIN_HRA_VAR a default "
        "of 0 so the formula resolves even if a process list does not run the section. Lesson: when a new "
        "section populates a variable, check every process list that uses the dependent formula.",
        [("Process List", "GPIN_OFF_PL", "Modified", "Added GPIN_HRA_SEC"),
         ("Variable", "GPIN_HRA_VAR", "Modified", "Default value 0")],
        [("Process List GPIN_OFF_PL — after", "10  GPIN_EARN_SEC\n15  GPIN_HRA_SEC   <-- added\n20  GPIN_DED_SEC")],
        "None.", ["Off-cycle run: Success — PASS"], "Off-cycle payroll, India."),

    bug("global payroll india", "2297001", "Payslip font size", "Low",
        "Payslip text is too small when printed.", "Style sheet used 7pt font.", "Changed to 9pt.",
        [("Style Sheet", "GPIN_PSLP_SS", "Modified", "Font size")],
        [("Style GPIN_PSLP_SS", "font-size: 9pt")], "None.", ["Printed payslip readable — PASS"], "Display only."),

    bug("global payroll india", "2296540", "Provident fund wage ceiling 2025", "Medium",
        "PF contribution exceeds the statutory ceiling.", "Bracket GPIN_PF_CEIL_BRK outdated.",
        "Updated ceiling to 15000.",
        [("Bracket", "GPIN_PF_CEIL_BRK", "Modified", "Ceiling 15000")],
        [("Bracket GPIN_PF_CEIL_BRK", "Ceiling 15000")], "None.", ["PF capped — PASS"], "PF only."),

    # Similar to the pi56 Canada failure
    bug("global payroll canada", "2299102", "Rehired employees get zero prorated earnings", "High",
        "Employees rehired mid-period were paid nothing for the period.",
        "The date variable used by the proration formula was set only for new hires. For rehires it had "
        "no value, and the date arithmetic on an empty date returned zero.",
        "Set the variable for both HIR and REH actions and default it to the period begin date when no "
        "hire or rehire happened in the period.",
        [("Section", "GPCA_START_SEC", "Modified", "Handles REH action"),
         ("Variable", "GPCA_START_DT_VAR", "Modified", "Default = period begin date")],
        [("Section GPCA_START_SEC — after",
          "IF ACTION IN ('HIR','REH') AND ACTION_DT BETWEEN PRD_BGN_DT AND PRD_END_DT\n"
          "   THEN GPCA_START_DT_VAR = ACTION_DT\nELSE GPCA_START_DT_VAR = PRD_BGN_DT\nEND-IF")],
        "None.", ["Rehire on day 12: 60% paid — PASS"], "Proration, Canada."),

    bug("global payroll canada", "2299150", "ROE report blank insurable hours", "Medium",
        "Record of Employment shows blank insurable hours.", "SQR GPCAROE skipped the hours accumulator.",
        "Read accumulator GPCA_INS_HRS.",
        [("SQR", "GPCAROE", "Modified", "Get-Hours")],
        [("SQR GPCAROE", "begin-procedure Get-Hours ... end-procedure")], "None.", ["ROE hours filled — PASS"],
        "ROE only."),

    bug("global payroll spain", "2299300", "IRPF withholding for minors", "Medium",
        "IRPF withholding applied to minors below the threshold.", "Bracket missing age condition.",
        "Added age condition.",
        [("Bracket", "GP_ESP_IRPF_BRK", "Modified", "Age condition")],
        [("Bracket GP_ESP_IRPF_BRK", "Age < 18 → 0%")], "None.", ["Minor: no IRPF — PASS"], "Spain IRPF."),
]

if __name__ == "__main__":
    root = config.BUGS_ROOT / f"pi{IMAGE}"
    made = []
    for b in PAST:
        folder = root / b["product"] / b["number"]
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("codechange.*"):
            old.unlink()
        path = folder / "codechange.docx"
        write_docx(b, path, image=IMAGE)
        made.append(path)
    as_doc = to_doc(made)
    print(f"{len(made)} past-image documents ({'.doc' if as_doc else '.docx'}) under {root}")
    for b in PAST:
        print(f"  {b['product']:26} {b['number']}  {b['title']}")
