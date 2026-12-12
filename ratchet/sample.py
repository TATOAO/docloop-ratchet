"""Generate disposable, byte-reproducible smoke inputs. No corpus registration."""

from io import BytesIO
from xml.etree import ElementTree
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZipInfo

from .protocol import digest, write, validate

TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
PAGE = """<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>
<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/>
</w:sectPr>"""


def paragraph(text, *, title=False):
    props = '<w:spacing w:after="160"/>' + ('<w:jc w:val="center"/>' if title else '')
    content = '<w:br w:type="page"/>'.join(f'<w:t>{escape(s)}</w:t>' for s in text.split('\f'))
    return (f'<w:p><w:pPr>{props}</w:pPr><w:r><w:rPr>'
            '<w:rFonts w:ascii="Arial" w:hAnsi="Arial"/>'
            f'<w:sz w:val="{36 if title else 24}"/></w:rPr>{content}</w:r></w:p>')


def sample(out):
    documents = {
        "paragraphs": paragraph("Field notes", title=True) + paragraph("The tide turned at noon.")
                      + paragraph("Two boats returned before sunset."),
        "wrap": paragraph("The small ferry crosses the channel between the mainland and the island. "
                          "The first morning departure carries supplies for the village shop. "
                          "Passengers wait beside the red sign at the end of the pier."),
        "page-break": paragraph("Outbound journey\fReturn journey"),
    }
    files = out / "corpus"
    files.mkdir(parents=True)
    cases = []
    for name, body in documents.items():
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
               f'<w:body>{body}{PAGE}</w:body></w:document>')
        data = BytesIO()
        with ZipFile(data, "w") as doc:
            for part, value in [("[Content_Types].xml", TYPES), ("_rels/.rels", RELS), ("word/document.xml", xml)]:
                info = ZipInfo(part)  # fixed timestamp and storage method
                info.create_system = 0
                doc.writestr(info, value)
        sha = digest(data.getvalue())
        (files / f"{sha}.docx").write_bytes(data.getvalue())
        features = sorted({"w:" + el.tag.split("}")[1] for el in ElementTree.fromstring(xml).iter()})
        cases.append(dict(id=name, sha256=sha, split="train", origin="synthesized", language=["en"],
                          source={"generator": "ratchet/sample.py"}, license="Apache-2.0",
                          redistributable=True, features=features, views=[{"revisions": "final"}]))
    corpus = dict(schema="docloop.corpus/1", id="render-smoke-v1", cases=cases)
    validate("loop", "Corpus", corpus)
    write(out / "corpus.json", corpus)
