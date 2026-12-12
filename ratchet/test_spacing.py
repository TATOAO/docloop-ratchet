"""Check the full advisory input set against the exact public snapshot."""

import tempfile
import unittest
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .protocol import read, sha256
from .sample import W, sample
from .spacing import controls, spacing


class SpacingTest(unittest.TestCase):
    def test_break_and_mark_controls(self):
        expected = {
            "breaks": (12, "9a79131c493dd6938a8dc11b01a2f15e69c3adbf1b6eb432415953bc247d59c6"),
            "marks": (6, "029c76fbfea9a43edebed60ff25c5fee39c382c2bd98eaf78dab48329bd34b41"),
        }
        for suite, (count, digest) in expected.items():
            with self.subTest(suite=suite), tempfile.TemporaryDirectory() as temp:
                out = Path(temp)
                controls(out, suite)
                self.assertEqual(sha256(out / "corpus.json"), digest)
                self.assertEqual(len(list((out / "corpus").glob("*.docx"))), count)

    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            spacing(out)
            manifest = out / "corpus.json"
            self.assertEqual(sha256(manifest), "da952fc2646dd066400a89447417a5a132eec176e46ac705ddad3f5b51fc997d")
            cases = read(manifest)["cases"]
            self.assertEqual(Counter(c["split"] for c in cases), {"train": 12, "regression": 3})
            files = out / "corpus"
            self.assertEqual(len(list(files.iterdir())), len(cases))
            for case in cases:
                path = files / f'{case["sha256"]}.docx'
                self.assertEqual(sha256(path), case["sha256"])
                with ZipFile(path) as doc:
                    self.assertIsNone(doc.testzip())
                    xml = ET.fromstring(doc.read("word/document.xml"))
                if case["origin"] == "reduced":
                    self.assertIn(case["reduced_from"], {c["id"] for c in cases if c["split"] == "train"})
                    self.assertEqual(len(xml.findall(f".//{{{W}}}p")), 1)

    def test_smoke_prefix(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample(root / "small")
            spacing(root / "large")
            smoke = read(root / "small/corpus.json")["cases"]
            self.assertEqual(len(smoke), 3)
            self.assertEqual(read(root / "large/corpus.json")["cases"][:3], smoke)
