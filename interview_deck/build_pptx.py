"""Build the Mercans interview deck with PowerPoint itself (COM), then export PNGs for checking.

python build_pptx.py <output.pptx> <png_dir>
"""
import os
import re
import sys

import pythoncom
import win32com.client

OUT, PNG_DIR = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
W, H = 960, 540

# ---------------------------------------------------------------- palette
def rgb(h):
    h = h.lstrip("#")
    return int(h[0:2], 16) + int(h[2:4], 16) * 256 + int(h[4:6], 16) * 65536

INK, TEAL, TEAL_SOFT = "12332F", "0F766E", "DDF0EC"
AMBER, AMBER_SOFT = "B45309", "FCEBD3"
TEXT, MUTED, PANEL, WHITE, LINE = "334155", "64748B", "F1F5F4", "FFFFFF", "D5DEDC"
HEAD, BODY, MONO = "Cambria", "Calibri", "Consolas"

# ---------------------------------------------------------------- helpers
def shape(sl, kind, x, y, w, h, fill=None, line=None, name=None):
    s = sl.Shapes.AddShape(kind, x, y, w, h)
    if fill:
        s.Fill.Visible = -1
        s.Fill.Solid()
        s.Fill.ForeColor.RGB = rgb(fill)
    else:
        s.Fill.Visible = 0
    if line:
        s.Line.Visible = -1
        s.Line.ForeColor.RGB = rgb(line)
        s.Line.Weight = 1
    else:
        s.Line.Visible = 0
    s.Shadow.Visible = 0
    if kind == 5:
        s.Adjustments.SetItem(1, 0.08)
    if name:
        s.Name = name
    s.TextFrame.TextRange.Text = ""
    return s


def rect(sl, x, y, w, h, fill=None, line=None, rounded=True, name=None):
    return shape(sl, 5 if rounded else 1, x, y, w, h, fill, line, name)


def fill_text(s, paras, size=14, color=TEXT, font=BODY, align=1, anchor=1, margin=6, line_sp=None):
    """paras: list of str or dict(t, size, bold, color, font, bullet, after, italic, align).
    '**x**' inside t makes x bold."""
    tf = s.TextFrame
    tf.WordWrap = -1
    tf.AutoSize = 0
    tf.MarginLeft = tf.MarginRight = margin
    tf.MarginTop = tf.MarginBottom = margin * 0.6
    tf.VerticalAnchor = anchor
    items = [p if isinstance(p, dict) else {"t": p} for p in paras]
    plain, bolds = [], []
    for it in items:
        segs = re.split(r"(\*\*.+?\*\*)", it["t"])
        txt, spans = "", []
        for sg in segs:
            if sg.startswith("**") and sg.endswith("**"):
                spans.append((len(txt), len(sg) - 4))
                txt += sg[2:-2]
            else:
                txt += sg
        plain.append(txt)
        bolds.append(spans)
    tr = tf.TextRange
    tr.Text = "\r".join(plain)
    for i, it in enumerate(items, 1):
        p = tr.Paragraphs(i)
        f = p.Font
        f.Name = it.get("font", font)
        f.Size = it.get("size", size)
        f.Bold = -1 if it.get("bold") else 0
        f.Italic = -1 if it.get("italic") else 0
        f.Color.RGB = rgb(it.get("color", color))
        pf = p.ParagraphFormat
        pf.Alignment = it.get("align", align)
        pf.SpaceAfter = it.get("after", 4)
        pf.SpaceBefore = 0
        if line_sp:
            pf.SpaceWithin = line_sp
        if it.get("bullet"):
            pf.Bullet.Visible = -1
            pf.Bullet.Character = 8226
            pf.Bullet.Font.Color.RGB = rgb(it.get("bullet_color", TEAL))
            p.IndentLevel = 1
            s.TextFrame.Ruler.Levels(1).FirstMargin = 0
            s.TextFrame.Ruler.Levels(1).LeftMargin = 14
        else:
            pf.Bullet.Visible = 0
        for start, ln in bolds[i - 1]:
            if ln > 0:
                p.Characters(start + 1, ln).Font.Bold = -1
    return s


def tb(sl, x, y, w, h, paras, name=None, **kw):
    s = sl.Shapes.AddTextbox(1, x, y, w, h)
    if name:
        s.Name = name
    return fill_text(s, paras, **kw)


def circle(sl, x, y, d, fill, label, size=13, color=WHITE, name=None):
    s = shape(sl, 9, x, y, d, d, fill, name=name)
    fill_text(s, [{"t": label, "bold": True, "size": size, "color": color, "align": 2}], anchor=3, margin=0)
    return s


def arrow(sl, x, y, w=18, h=16, color=MUTED, down=False):
    return shape(sl, 36 if down else 33, x, y, w, h, color)


def header(sl, badge, title, kicker=None):
    if badge:
        circle(sl, 40, 30, 36, TEAL, badge, size=13 if len(badge) < 2 else (11 if len(badge) < 3 else 9), name="Badge")
        x = 88
    else:
        x = 40
    tb(sl, x, 26, 900 - x, 42, [{"t": title, "size": 26, "bold": True, "font": HEAD, "color": INK}],
       margin=0, anchor=3, name="Title")
    if kicker:
        tb(sl, x, 70, 900 - x, 22, [{"t": kicker, "size": 13, "color": MUTED}], margin=0, name="Kicker")


def footer(sl, n):
    tb(sl, 40, 512, 600, 18, [{"t": "Mercans interview · QA in payroll configuration", "size": 9, "color": MUTED}],
       margin=0, name="Footer")
    tb(sl, 860, 512, 60, 18, [{"t": str(n), "size": 9, "color": MUTED, "align": 3}], margin=0, name="Page")


def notes(sl, text):
    sl.NotesPage.Shapes.Placeholders(2).TextFrame.TextRange.Text = text


def bg(sl, color):
    sl.FollowMasterBackground = 0
    sl.Background.Fill.Solid()
    sl.Background.Fill.ForeColor.RGB = rgb(color)


# ---------------------------------------------------------------- deck
pythoncom.CoInitialize()
app = win32com.client.Dispatch("PowerPoint.Application")
pres = app.Presentations.Add(0)                      # no window: the user's open decks are not touched
pres.PageSetup.SlideWidth, pres.PageSetup.SlideHeight = W, H
n = 0


def new_slide(dark=False):
    global n
    n += 1
    sl = pres.Slides.Add(n, 12)                      # blank layout
    bg(sl, INK if dark else WHITE)
    return sl


try:
    # 1 ---------------------------------------------------------- title
    sl = new_slide(dark=True)
    tb(sl, 60, 150, 840, 24, [{"t": "INTERVIEW DISCUSSION · MERCANS", "size": 14, "bold": True, "color": "F6C27A"}], margin=0)
    tb(sl, 60, 180, 840, 70, [{"t": "QA in Payroll Configuration", "size": 46, "bold": True, "font": HEAD, "color": WHITE}], margin=0)
    tb(sl, 60, 258, 840, 34, [{"t": "Vision, validation at scale, governance and my first 90 days", "size": 20, "color": TEAL_SOFT}], margin=0)
    for i, (word, rest) in enumerate([("AI", "suggests"), ("Automation", "verifies"), ("Humans", "approve")]):
        c = rect(sl, 60 + i * 200, 360, 184, 44, fill="1C4A45")
        fill_text(c, [{"t": f"**{word}** {rest}", "size": 15, "color": WHITE, "align": 2}], anchor=3)
    notes(sl, "Introduce yourself in one line. The deck follows the five focus areas, with a live demo in the middle.")

    # 2 ---------------------------------------------------------- agenda
    sl = new_slide()
    header(sl, None, "What I’ll cover", "The five focus areas, in order")
    rows = [("1", "Vision for QA in payroll configuration", "Next 3 years: onboarding and after onboarding, with trade-offs"),
            ("2", "AI test automation: pilot to production", "Obstacles, resistance and what I did about them"),
            ("3", "Automated validation at scale", "API-driven testing, accuracy evidence, where humans review"),
            ("4", "Compliance and quality governance", "Audit-ready evidence, root cause and corrective action"),
            ("5", "Leadership, adoption and first 90 days", "How I would start and bring the team along")]
    for i, (num, t, sub) in enumerate(rows):
        y = 108 + i * 76
        rect(sl, 40, y, 880, 64, fill=PANEL)
        circle(sl, 56, y + 14, 36, TEAL, num, size=15)
        tb(sl, 108, y + 8, 600, 26, [{"t": t, "size": 17, "bold": True, "color": INK}], margin=0)
        tb(sl, 108, y + 34, 640, 22, [{"t": sub, "size": 13, "color": MUTED}], margin=0)
        if num == "3":
            chip = rect(sl, 790, y + 18, 110, 28, fill=AMBER)
            fill_text(chip, [{"t": "Live demo", "size": 12, "bold": True, "color": WHITE, "align": 2}], anchor=3, margin=2)
    footer(sl, n)
    notes(sl, "Map the talk to their five focus areas so they can tick them off.")

    # 3 ---------------------------------------------------------- vision, phase A
    def vision_card(sl, letter, title, col, today, future, qa):
        x, w = 180, 600                              # one phase per slide, centred
        rect(sl, x, 104, w, 250, fill=PANEL)
        circle(sl, x + 20, 120, 34, col, letter, size=15)
        tb(sl, x + 64, 122, w - 80, 30, [{"t": title, "size": 18, "bold": True, "color": INK}], margin=0, anchor=3)
        tb(sl, x + 20, 170, w - 40, 230, [
            {"t": "TODAY", "size": 12, "bold": True, "color": MUTED, "after": 2},
            {"t": today, "size": 16, "after": 14},
            {"t": "IN 3 YEARS", "size": 12, "bold": True, "color": TEAL, "after": 2},
            {"t": future, "size": 16, "after": 14},
            {"t": "QA’S ROLE", "size": 12, "bold": True, "color": AMBER, "after": 2},
            {"t": qa, "size": 16, "bold": True, "color": INK}], margin=0)

    sl = new_slide()
    header(sl, "1", "QA in configuration: the next 3 years", "The product will evolve the AI way. I look at it in two phases. Phase A first.")
    vision_card(sl, "A", "Onboarding a new company", TEAL,
                "Consultant maps fields and configures by hand",
                "AI reads the client’s tables and files, then suggests the mapping and configuration",
                "Evaluate the AI: golden sets, evals, guardrails, human sign-off")
    footer(sl, n)
    notes(sl, "Two phases; start with onboarding. AI suggests the mapping, QA evaluates the AI. "
              "The next slide shows the onboarding example; phase B comes after it.")

    # 4 ---------------------------------------------------------- onboarding + trade-offs
    sl = new_slide()
    header(sl, "1A", "Onboarding a new company with AI", "Example: field mapping. Today manual; in 3 years AI suggests it.")
    steps = [("Client tables and files", PANEL, INK), ("AI suggests the field mapping", TEAL_SOFT, INK),
             ("QA evals against the golden set", TEAL, WHITE), ("Human approves", AMBER_SOFT, INK),
             ("Configuration goes live", PANEL, INK)]
    for i, (t, f, c) in enumerate(steps):
        x = 40 + i * 182
        b = rect(sl, x, 104, 152, 58, fill=f)
        fill_text(b, [{"t": t, "size": 13, "bold": True, "color": c, "align": 2}], anchor=3)
        if i < 4:
            arrow(sl, x + 157, 125, 20, 16)
    rect(sl, 40, 186, 425, 250, fill=PANEL)
    tb(sl, 60, 200, 390, 270, [
        {"t": "QA’s role", "size": 17, "bold": True, "color": INK, "after": 10},
        {"t": "Build the **golden set** of known-correct mappings", "bullet": True, "after": 8},
        {"t": "**Evals** score every AI suggestion before anyone uses it", "bullet": True, "after": 8},
        {"t": "**Human verification** on high-risk items: tax, net pay", "bullet": True, "after": 8},
        {"t": "**Guardrails**: what AI may apply on its own, and what it may not", "bullet": True, "after": 8},
        {"t": "**Security**: masked data, every change logged", "bullet": True}], size=15, margin=0)
    rect(sl, 495, 186, 425, 250, fill=AMBER_SOFT)
    tb(sl, 515, 200, 390, 270, [
        {"t": "Trade-offs", "size": 17, "bold": True, "color": INK, "after": 10},
        {"t": "**High risk vs. review effort:** 100% human review won’t scale, so review by risk and sample the rest",
         "bullet": True, "bullet_color": AMBER, "after": 8},
        {"t": "**Cost:** building, training and maintaining the model is high until it stabilises",
         "bullet": True, "bullet_color": AMBER, "after": 8},
        {"t": "**Skills:** payroll domain plus AI knowledge is a rare combination, so train the team",
         "bullet": True, "bullet_color": AMBER, "after": 8},
        {"t": "**Gain:** a large cut in manual mapping effort and onboarding time",
         "bullet": True, "bullet_color": AMBER}], size=14.5, margin=0)
    footer(sl, n)
    notes(sl, "Onboarding example: field mapping. AI suggests, QA proves it with evals against a golden set, a human approves "
              "the risky parts. Trade-offs: cannot review 100%, model cost until it stabilises, rare skill mix.")

    # 5 ---------------------------------------------------------- vision, phase B
    sl = new_slide()
    header(sl, "1", "QA in configuration: the next 3 years", "Phase B: once the company is live.")
    vision_card(sl, "B", "After onboarding: maintenance", AMBER,
                "Read each FDD change, build data sets, test the API by hand",
                "AI turns each FDD or law change into rules and test data; automation runs them at scale",
                "Approve the rules, own the golden data, review the evidence")
    tb(sl, 40, 384, 880, 26, [{"t": "Less manual effort, not less accountability: payroll is money, tax and law",
                               "size": 15, "italic": True, "color": TEAL, "align": 2}], margin=0)
    footer(sl, n)
    notes(sl, "After onboarding: every FDD or law change turns into rules and tests; that is focus area 3. "
              "QA does not disappear; the way we work changes.")

    # 6 ---------------------------------------------------------- after onboarding: today vs future
    sl = new_slide()
    header(sl, "1B", "After onboarding: validation at scale", "Links to focus area 3. Example: an OBBBA change tested through the APIs.")
    tb(sl, 40, 110, 110, 40, [{"t": "TODAY", "size": 12, "bold": True, "color": MUTED}], margin=0, anchor=3)
    for i, t in enumerate(["Read the FDD changes", "Prepare data sets by hand", "Call the API", "Verify the results"]):
        x = 150 + i * 195
        b = rect(sl, x, 104, 170, 50, fill=PANEL)
        fill_text(b, [{"t": t, "size": 13, "color": INK, "align": 2}], anchor=3)
        if i < 3:
            arrow(sl, x + 174, 121, 16, 14)
    tb(sl, 150, 158, 770, 20, [{"t": "Manual, slow, and only the combinations someone thought of", "size": 12, "italic": True, "color": MUTED}], margin=0)
    tb(sl, 40, 202, 110, 44, [{"t": "IN 3 YEARS", "size": 12, "bold": True, "color": TEAL}], margin=0, anchor=3)
    fut = [("Upload the FDD", TEAL_SOFT, INK), ("AI drafts rules, quoting the FDD", TEAL_SOFT, INK),
           ("Human approves", AMBER, WHITE), ("Generate every combination", TEAL, WHITE),
           ("API tests + JMeter load", TEAL, WHITE), ("Evidence pack", INK, WHITE)]
    for i, (t, f, c) in enumerate(fut):
        x = 150 + i * 130
        b = rect(sl, x, 196, 112, 56, fill=f)
        fill_text(b, [{"t": t, "size": 11.5, "bold": True, "color": c, "align": 2}], anchor=3, margin=4)
        if i < 5:
            arrow(sl, x + 114, 217, 14, 14)
    tb(sl, 150, 256, 770, 20, [{"t": "AI only reads the FDD. From there on it is deterministic: same input, same result.",
                                "size": 12, "italic": True, "color": TEAL}], margin=0)
    stats = [("148", "test cases from one FDD"), ("160 / 160", "API tests passed"),
             ("0% errors", "200 batches × 50 jobs, 10 client systems")]
    for i, (big, lab) in enumerate(stats):
        x = 40 + i * 300
        rect(sl, x, 300, 280, 110, fill=PANEL)
        tb(sl, x + 18, 314, 250, 44, [{"t": big, "size": 30, "bold": True, "font": HEAD, "color": TEAL}], margin=0)
        tb(sl, x + 18, 362, 250, 40, [{"t": lab, "size": 13, "color": TEXT}], margin=0)
    tb(sl, 40, 432, 880, 40, [{"t": "**Human review stays at:** rule approval · expected values · go-live sign-off",
                               "size": 14, "color": INK}], margin=0)
    footer(sl, n)
    notes(sl, "Today we read the FDD and hand-build data sets. In my approach the FDD is the only input: AI drafts the rules "
              "with a quote from the FDD, a human approves, then everything is generated and run. Numbers are from my demo.")

    # 6 ---------------------------------------------------------- OBBBA in the APIs: Trump accounts
    sl = new_slide()
    header(sl, "1B·3", "OBBBA change: maintenance meets API testing", "Covers 1B (after onboarding: maintenance) and 3 (API-driven testing). Trump accounts at a high level.")
    rect(sl, 40, 104, 250, 152, fill=TEAL_SOFT)
    tb(sl, 56, 116, 222, 134, [
        {"t": "HR · Job API", "size": 15, "bold": True, "color": INK, "after": 6},
        {"t": "No tax on tips: new **soc_code** and **ttoc_code** on every job", "size": 14, "after": 10},
        {"t": "Shown in the live demo", "size": 13, "italic": True, "color": TEAL}], margin=0)
    rect(sl, 40, 270, 250, 166, fill=AMBER_SOFT)
    tb(sl, 56, 282, 222, 150, [
        {"t": "Payroll · Contribution API", "size": 15, "bold": True, "color": INK, "after": 6},
        {"t": "Trump accounts: employer and employee contributions for an employee’s child", "size": 14, "after": 8},
        {"t": "New element, annual limits, tax treatment, file to the account provider", "size": 14}], margin=0)
    tb(sl, 312, 100, 608, 22, [{"t": "Trump accounts: what we verify", "size": 16, "bold": True, "color": INK}], margin=0)
    facts = [("$2,500", "employer, per employee per year, tax-free"), ("$5,000", "all contributions per child per year"),
             ("4 Jul 2026", "first contributions allowed")]
    for i, (big, lab) in enumerate(facts):
        x = 312 + i * 204
        rect(sl, x, 126, 196, 62, fill=PANEL)
        tb(sl, x + 10, 129, 180, 28, [{"t": big, "size": 20, "bold": True, "font": HEAD, "color": AMBER}], margin=0)
        tb(sl, x + 10, 157, 180, 30, [{"t": lab, "size": 10.5, "color": TEXT}], margin=0)
    code = rect(sl, 312, 196, 604, 74, fill=INK, rounded=True)
    fill_text(code, [
        {"t": "POST /api/clients/{client_id}/employees/{emplid}/trump-account", "font": MONO, "size": 10.5, "color": "F6C27A", "after": 3},
        {"t": '{"child_id": "CH-01", "child_dob": "2019-05-14", "start_date": "2026-07-04",', "font": MONO, "size": 10.5, "color": TEAL_SOFT, "after": 0},
        {"t": ' "employer_annual": 2500, "employee_annual": 1500}', "font": MONO, "size": 10.5, "color": TEAL_SOFT}],
        margin=10, anchor=3)
    cases = [("Case", "Input", "Expected"),
             ("Within limits", "employer 2,500 + employee 1,500", "201 · employer part not taxable"),
             ("Employer over cap", "employer 3,000", "422 employer_limit_exceeded *"),
             ("Child over cap", "3,000 + 2,500 for one child", "422 annual_limit_exceeded"),
             ("Before program start", "start 2026-06-01", "422 before_program_start"),
             ("Child not eligible", "child aged 18 or over", "422 beneficiary_not_eligible")]
    t = sl.Shapes.AddTable(len(cases), 3, 312, 280, 604, 170)
    t.Table.ApplyStyle("{2D5ABB26-0587-4C30-8999-92F81FD0307C}")
    for j, wcol in enumerate([140, 214, 250], 1):
        t.Table.Columns(j).Width = wcol
    for i, row in enumerate(cases, 1):
        for j, val in enumerate(row, 1):
            cell = t.Table.Cell(i, j)
            cs = cell.Shape
            cs.Fill.Visible = -1
            cs.Fill.Solid()
            cs.Fill.ForeColor.RGB = rgb(TEAL if i == 1 else (PANEL if i % 2 == 0 else WHITE))
            tr = cs.TextFrame.TextRange
            tr.Text = val
            tr.Font.Name = MONO if (j == 3 and i > 1 and not val.startswith("201")) else BODY
            tr.Font.Size = 10.5 if tr.Font.Name == MONO else 11.5
            tr.Font.Bold = -1 if i == 1 else 0
            tr.Font.Color.RGB = rgb(WHITE if i == 1 else (INK if j == 1 else TEXT))
            cs.TextFrame.MarginTop = cs.TextFrame.MarginBottom = 3
            cs.TextFrame.MarginLeft = 6
        t.Table.Rows(i).Height = 26
    tb(sl, 40, 452, 880, 30, [{"t": "* Or the excess becomes taxable, as the FDD decides. High level only: limits per OBBBA; exact payroll and "
                               "W-2 treatment to confirm with IRS guidance. Endpoint and error names are illustrative.",
                               "size": 9.5, "italic": True, "color": MUTED}], margin=0)
    footer(sl, n)
    notes(sl, "OBBBA lands in two APIs. HR: SOC and TTOC on the job, which is my demo. Payroll: Trump accounts, employer up to "
              "2,500 a year tax-free, 5,000 a year per child in total, contributions from 4 July 2026. Each limit becomes a "
              "boundary test: at the cap, over the cap, before the start date, child not eligible. Same generator approach.")

    # 7 ---------------------------------------------------------- demo
    sl = new_slide()
    header(sl, "3", "Demo: from FDD to API tests", "OBBBA tipped occupations: SOC and TTOC codes on the Job API")
    flow = [("1", "Upload FDD", "Word document from product", TEAL),
            ("2", "AI extracts rules", "gpt-4o · each rule quotes the FDD", TEAL),
            ("3", "Human approves", "nothing runs on a draft", AMBER),
            ("4", "Generate data", "148 cases · no AI", TEAL),
            ("5", "API tests", "pytest · 160 passed", TEAL),
            ("6", "Load test", "JMeter · 10 clients · 0% errors", TEAL)]
    line = sl.Shapes.AddLine(100, 140, 860, 140)
    line.Line.ForeColor.RGB = rgb(LINE)
    line.Line.Weight = 2
    for i, (num, t, sub, col) in enumerate(flow):
        cx = 100 + i * 152
        circle(sl, cx - 22, 118, 44, col, num, size=16)
        tb(sl, cx - 72, 170, 144, 24, [{"t": t, "size": 14, "bold": True, "color": INK, "align": 2}], margin=0)
        tb(sl, cx - 72, 194, 144, 40, [{"t": sub, "size": 11.5, "color": MUTED, "align": 2}], margin=0)
    boxes = [("AI is used once", ["Only step 2, reading the FDD", "About $0.02 per FDD, then cached", "Rerun costs nothing"], TEAL_SOFT),
             ("Repeatable after that", ["Reference data read from the API", "Same input, same result", "Every case traces to an FDD sentence"], PANEL),
             ("What the checks caught", ["Small model put the feature switch in a rule: schema rejected it",
                                         "AI returned a wrong parameter name: a bulk test failed"], AMBER_SOFT)]
    for i, (t, items, f) in enumerate(boxes):
        x = 40 + i * 300
        rect(sl, x, 262, 280, 160, fill=f)
        tb(sl, x + 16, 276, 250, 140, [{"t": t, "size": 15, "bold": True, "color": INK, "after": 8}] +
           [{"t": s, "bullet": True, "after": 6, "bullet_color": AMBER if i == 2 else TEAL} for s in items],
           size=14, margin=0)
    footer(sl, n)
    notes(sl, "Live demo in QA Studio: start from nothing, upload the FDD, extract, approve, generate, run API tests, run JMeter. "
              "Point out the FDD quote next to every rule, and the 207 and 422 answers that JMeter counts as correct.")

    # 8 ---------------------------------------------------------- pilot to production
    sl = new_slide()
    header(sl, "2", "From pilot to production", "Obstacles I met taking AI test generation into real use, and what I did")
    obs = [("Team resistance and new skills", "Training and pairing on real work; show the time it saves, keep people in control"),
           ("The model makes mistakes", "Plan 3–4 iterations to stabilise; evals on every prompt or model change"),
           ("Token cost", "Use tokens efficiently: cache results, send only what is needed, smaller model where it is safe"),
           ("Systems depend on each other", "Test generation needs a well-explained FDD from the product manager: agree a template")]
    for i, (o, d) in enumerate(obs):
        x, y = 40 + (i % 2) * 455, 110 + (i // 2) * 170
        rect(sl, x, y, 425, 150, fill=PANEL)
        circle(sl, x + 18, y + 18, 30, AMBER, str(i + 1), size=13)
        tb(sl, x + 60, y + 16, 350, 36, [{"t": "OBSTACLE", "size": 10.5, "bold": True, "color": AMBER, "after": 0},
                                         {"t": o, "size": 16, "bold": True, "color": INK}], margin=0)
        tb(sl, x + 60, y + 64, 350, 80, [{"t": "WHAT I DID", "size": 10.5, "bold": True, "color": TEAL, "after": 2},
                                         {"t": d, "size": 14.5}], margin=0)
    footer(sl, n)
    notes(sl, "Use a real story for each: who resisted, what broke, how many iterations it took, what it cost.")

    # 9 ---------------------------------------------------------- governance
    sl = new_slide()
    header(sl, "4", "Compliance and quality governance", "Evidence an auditor can follow, and defects that teach us something")
    tb(sl, 40, 102, 400, 24, [{"t": "Audit-ready evidence", "size": 16, "bold": True, "color": INK}], margin=0)
    chain = [("FDD sentence", "the requirement, quoted"), ("Rule", "who approved it, and when"),
             ("Test case", "linked to its rule ID"), ("Result", "pass or fail, run ID, version"),
             ("Evidence pack", "stored with the release")]
    for i, (t, d) in enumerate(chain):
        y = 132 + i * 68
        b = rect(sl, 40, y, 400, 50, fill=TEAL if i == 4 else PANEL)
        fill_text(b, [{"t": f"**{t}**  ·  {d}", "size": 13, "color": WHITE if i == 4 else INK}], anchor=3, margin=12)
        if i < 4:
            arrow(sl, 232, y + 52, 16, 14, down=True)
    tb(sl, 490, 102, 430, 24, [{"t": "Root cause and corrective action", "size": 16, "bold": True, "color": INK}], margin=0)
    rca = [("Detect", "test failure, reconciliation difference or client report"),
           ("Classify the cause", "configuration · data · unclear FDD · AI error · code"),
           ("Fix and protect", "fix it, then add a regression test so it cannot return"),
           ("Track trends", "repeat causes fix the process, e.g. a better FDD template")]
    for i, (t, d) in enumerate(rca):
        y = 132 + i * 84
        rect(sl, 490, y, 430, 72, fill=AMBER_SOFT if i == 1 else PANEL)
        circle(sl, 504, y + 18, 34, AMBER, str(i + 1), size=14)
        tb(sl, 552, y + 10, 356, 56, [{"t": t, "size": 14, "bold": True, "color": INK, "after": 2},
                                      {"t": d, "size": 12.5}], margin=0)
    footer(sl, n)
    notes(sl, "Traceability is the audit answer: from FDD sentence to rule to test to result, with approvals. RCA: classify "
              "every defect, fix it, add a regression test, and act on trends.")

    # 10 --------------------------------------------------------- 90 days
    sl = new_slide()
    header(sl, "5", "Leadership, adoption and my first 90 days", "Learn first, prove value small, then scale with the team")
    line = sl.Shapes.AddLine(150, 130, 810, 130)
    line.Line.ForeColor.RGB = rgb(LINE)
    line.Line.Weight = 2
    phases = [("Days 1–30", "Understand", ["How the systems, configuration and releases work", "Meet the team; find the biggest manual effort"]),
              ("Days 31–60", "Prototype", ["Pick one area where a tool fits, based on my experience", "Build it and demo the prototype"]),
              ("Days 61–90", "Pilot", ["Integrate with the system, based on complexity", "Run in parallel with the existing process; measure"])]
    for i, (d, t, items) in enumerate(phases):
        x = 40 + i * 300
        circle(sl, x + 118, 112, 36, TEAL, str(i + 1), size=15)
        rect(sl, x, 164, 280, 180, fill=PANEL)
        tb(sl, x + 18, 176, 250, 164, [{"t": d.upper(), "size": 11, "bold": True, "color": TEAL, "after": 0},
                                       {"t": t, "size": 20, "bold": True, "font": HEAD, "color": INK, "after": 10}] +
           [{"t": s, "bullet": True, "after": 8} for s in items], size=14.5, margin=0)
    b = rect(sl, 40, 366, 880, 64, fill=AMBER_SOFT)
    fill_text(b, [{"t": "**Adoption:** involve the team early · train and pair on real work · show time saved · humans stay in control",
                   "size": 14, "color": INK, "align": 2}], anchor=3, margin=12)
    footer(sl, n)
    notes(sl, "Do not promise a platform in 90 days. Learn, pick one area, prototype, pilot in parallel, measure, then scale.")

    # 11 --------------------------------------------------------- close
    sl = new_slide(dark=True)
    tb(sl, 60, 170, 840, 60, [{"t": "AI suggests · Automation verifies · Humans approve", "size": 30, "bold": True,
                               "font": HEAD, "color": WHITE, "align": 2}], margin=0)
    tb(sl, 60, 246, 840, 30, [{"t": "Less manual effort, not less accountability", "size": 18, "italic": True,
                               "color": TEAL_SOFT, "align": 2}], margin=0)
    tb(sl, 60, 340, 840, 30, [{"t": "Thank you · Questions", "size": 18, "bold": True, "color": "F6C27A", "align": 2}], margin=0)
    notes(sl, "Close with the one line, then invite questions.")

    os.makedirs(PNG_DIR, exist_ok=True)
    pres.SaveAs(OUT)
    for i in range(1, pres.Slides.Count + 1):
        pres.Slides(i).Export(os.path.join(PNG_DIR, f"slide-{i:02d}.png"), "PNG", 1600, 900)
    print("saved", OUT, pres.Slides.Count, "slides")
finally:
    pres.Close()
