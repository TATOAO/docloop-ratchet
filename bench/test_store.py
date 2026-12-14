import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from ratchet.sample import paragraph, store_document

from .store import Store, UploadError


def sample_docx(text="A small test document."):
    with tempfile.TemporaryDirectory() as tmp:
        sha, _ = store_document(Path(tmp), paragraph(text))
        return (Path(tmp) / f"{sha}.docx").read_bytes()


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_upload_creates_root_version(self):
        data = sample_docx()
        doc = self.store.upload(data, "report.docx")
        self.assertEqual(doc["root"], "v1")
        self.assertEqual(doc["visibility"], "operator")
        vdir = self.store.version_path(doc["id"], "v1")
        version = json.loads((vdir / "version.json").read_text())
        self.assertIsNone(version["parent"])
        self.assertEqual(version["ops"], [])
        self.assertEqual((vdir / "doc.docx").read_bytes(), data)

    def test_upload_same_file_twice_returns_same_document(self):
        data = sample_docx()
        first = self.store.upload(data, "a.docx")
        second = self.store.upload(data, "b.docx")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(self.store.document(first["id"], "operator")["versions"]), 1)

    def test_upload_rejects_non_docx(self):
        empty_zip = io.BytesIO()
        with zipfile.ZipFile(empty_zip, "w") as z:
            z.writestr("hello.txt", "hi")
        for data in (b"hello", empty_zip.getvalue(), bytes(32 * 2**20 + 1)):
            with self.assertRaises(UploadError):
                self.store.upload(data, "x.docx")
        self.assertEqual(list((self.root / "docs").glob("*")), [])

    def test_agent_cannot_see_operator_documents(self):
        doc = self.store.upload(sample_docx(), "private.docx")
        self.assertEqual(self.store.documents("agent"), [])
        with self.assertRaises(KeyError):
            self.store.document(doc["id"], "agent")
        self.assertEqual([d["id"] for d in self.store.documents("operator")], [doc["id"]])

    def test_log_appends_lines(self):
        doc = self.store.upload(sample_docx(), "a.docx")
        self.store.log(doc["id"], {"event": "one"})
        self.store.log(doc["id"], {"event": "two"})
        lines = (self.root / "docs" / doc["id"] / "log.jsonl").read_text().splitlines()
        events = [json.loads(line) for line in lines]
        self.assertEqual([e["event"] for e in events][-2:], ["one", "two"])
        self.assertTrue(all("time" in e for e in events))


if __name__ == "__main__":
    unittest.main()
