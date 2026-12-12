"""Reproduce the public paragraph spacing inputs and their three reductions."""

from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZipFile

from .sample import PAGE, W, smoke_cases, store_document, train_case, write_suite

PAPERS = {"a4": (11906, 16838), "letter": (12240, 15840), "a5": (8391, 11906)}
FONTS = [("arial", "Arial"), ("times", "Times New Roman"), ("calibri", "Calibri")]


def run(family, half_points, text):
    pieces = []
    for i, page in enumerate(text.split("\f")):
        if i:
            pieces.append('<w:br w:type="page"/>')
        for j, line in enumerate(page.split("\n")):
            if j:
                pieces.append("<w:br/>")
            if line:
                pieces.append(f'<w:t xml:space="preserve">{escape(line)}</w:t>')
    return (f'<w:r><w:rPr><w:rFonts w:ascii="{family}" w:hAnsi="{family}"/>'
            f'<w:sz w:val="{half_points}"/></w:rPr>{"".join(pieces)}</w:r>')


def paragraph(family, before, after, alignment, *runs):
    props = (f'<w:spacing w:before="{before}" w:after="{after}" w:line="240" w:lineRule="auto"/>'
             f'<w:jc w:val="{alignment}"/>')
    return f'<w:p><w:pPr>{props}</w:pPr>' + ''.join(run(family, *r) for r in runs) + '</w:p>'


def layouts(i):
    # Rotate paper sizes and margins across font families.
    a, b, c = [(1020, 1260, 1320, 1080), (1440, 1800, 1440, 1800), (900, 960, 1020, 1140)]
    paper = ["a4", "letter", "a5"]
    yield "flow", paper[i], [a, b, c][i], [
        (0, 100, "center", (31, "A day in the glasshouse")),
        (60, 240, "left", (21, "Rain collected on the canopy all night. At dawn the first visitors "
                          "waited in the small gallery while the staff opened the vents above the "
                          "orange trees. A cold breeze crossed the brick floor and stirred a tray of "
                          "green seedlings. After breakfast, the gardeners measured each plant and "
                          "marked a pencil line on the edge of its pot.")),
        (160, 0, "left", (25, "Every Friday the staff move the taller plants into a new room. "
                         "By the end of the month the visitors will see another row of bright leaves.")),
    ]
    yield "lines", paper[(i + 1) % 3], [c, a, b][i], [
        (0, 40, "left", (18, "Copper and clay\nPaint and paper\nGlass and stone")),
        (240, 140, "center", (28, "Open studio\nSaturday morning\nRoom seven")),
        (60, 120, "left", (23, "The kiln is cool.\nThe pots are dry.\nThe last bowl is blue.")),
        (120, 0, "center", (38, "Autumn show")),
    ]
    yield "sizes", paper[(i + 2) % 3], [b, c, a][i], [
        (0, 180, "center", (35, "Night sky calendar")),
        (220, 0, "left", (20, "In the "), (32, "east"), (20, " a pale star appears.")),
        (0, 80, "left", (26, "Before midnight\n"), (19, "The moon crosses the hill.")),
        (20, 180, "left", (22, "At the observatory the clock shows "),
         (28, "eleven"), (22, " minutes past the hour. The roof slides open as the clouds pass.")),
        (90, 0, "center", (24, "Evening notes" + ("\f" if i == 2 else "\n") + "Morning notes")),
    ]


def section(paper, margins):
    width, height = PAPERS[paper]
    top, right, bottom, left = margins
    return (f'<w:sectPr><w:pgSz w:w="{width}" w:h="{height}"/>'
            f'<w:pgMar w:top="{top}" w:right="{right}" w:bottom="{bottom}" w:left="{left}" '
            'w:header="480" w:footer="480" w:gutter="0"/></w:sectPr>')


def reduction(files, parent, index, length):
    # Preserve the original paragraph properties and run formatting.
    with ZipFile(files / f'{parent["sha256"]}.docx') as doc:
        tree = ET.fromstring(doc.read("word/document.xml"))
    para = tree.findall(f".//{{{W}}}p")[index]
    run = para.find(f"{{{W}}}r")
    if length is None:
        del run[4:]  # Keep run properties and the first two lines, including the break.
    else:
        text = run.find(f"{{{W}}}t")
        text.text = text.text[:length]
    ET.register_namespace("w", W)
    body = ET.tostring(para, encoding="unicode")
    sha, features = store_document(files, body, PAGE.replace("\n", ""))
    return dict(id=parent["id"] + ".r1", sha256=sha, split="regression", origin="reduced",
                features=features, source={"generator": "prepare.py"}, license="Apache-2.0",
                redistributable=True, language=["en"], views=[{"revisions": "final"}],
                reduced_from=parent["id"])


def spacing(out):
    files = out / "corpus"
    cases = smoke_cases(files)
    # Keep the original generator names and field order to reproduce the captured manifest.
    for i, (name, family) in enumerate(FONTS):
        for mode, paper, margins, paragraphs in layouts(i):
            body = "".join(paragraph(family, *p) for p in paragraphs)
            cases.append(train_case(files, f"{name}-{mode}-{paper}", body, "latin_train.py",
                                    section(paper, margins)))
    parents = {case["id"]: case for case in cases}
    for name, index, length in [("wrap", 0, 110), ("paragraphs", 1, 3), ("arial-lines-letter", 0, None)]:
        cases.append(reduction(files, parents[name], index, length))
    write_suite(out, "paragraph-spacing-advisory-v1", cases)


def control_paragraph(content, line=240, mark=""):
    return (f'<w:p><w:pPr><w:spacing w:after="0" w:line="{line}" w:lineRule="auto"/>'
            f'{mark}</w:pPr>{content}</w:p>')


def empty_lines():
    for size in (16, 24, 45, 72):
        for kind, text in (("blank", "One\nTwo\n\nFour\n \nSix"),
                           ("leading", "\nTwo\n\nFour"), ("tail", "One\nTwo\n")):
            body = "".join(control_paragraph(run("Arial", size, t)) for t in (text, "Next"))
            yield f"{kind}-{size}", body


def paragraph_marks():
    for kind, size in (("none", None), ("small", 16), ("large", 72)):
        mark = ('<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/>'
                f'<w:sz w:val="{size}"/></w:rPr>') if size else ""
        for line in (240, 300):
            parts = [(run("Arial", 24, "Start"), ""), ("", mark),
                     (run("Arial", 24, "Middle"), ""), (run("Arial", 24, "Tail\n"), mark),
                     (run("Arial", 24, "Next"), ""),
                     (run("Arial", 24, "Low\n") + run("Arial", 72, "\n") + run("Arial", 24, "High"), "")]
            yield f"{kind}-{line}", "".join(control_paragraph(text, line, props) for text, props in parts)


def controls(out, suite):
    name, source, examples = {
        "breaks": ("empty-line-breaks-v1", "empty.py", empty_lines),
        "marks": ("paragraph-marks-v1", "mark.py", paragraph_marks),
    }[suite]
    files = out / "corpus"
    files.mkdir(parents=True)
    cases = []
    for case, body in examples():
        sha, features = store_document(files, body, PAGE.replace("\n", ""))
        cases.append(dict(id=case, sha256=sha, split="train", origin="synthesized", features=features,
                          source={"generator": source}, license="Apache-2.0", redistributable=True,
                          language=["en"], views=[{"revisions": "final"}]))
    write_suite(out, name, cases)
