import json
import tempfile
import unittest
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from .pages import pair, rasterise


class PagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def pdf(self, pages):
        doc = pdfium.PdfDocument.new()
        for _ in range(pages):
            doc.new_page(612, 792)
        path = self.root / f"{pages}.pdf"
        doc.save(str(path))
        return path

    def test_rasterise_sizes_in_points(self):
        pages = rasterise(self.pdf(2), self.root / "out")
        self.assertEqual(len(pages), 2)
        self.assertEqual((pages[0]["width_pt"], pages[0]["height_pt"]), (612, 792))
        with Image.open(self.root / "out" / pages[1]["png"]) as image:
            self.assertEqual(image.size, (612 * 2, 792 * 2))
        self.assertEqual(json.loads((self.root / "out" / "pages.json").read_text()), pages)

    def test_rasterise_reuses_existing_pages(self):
        out = self.root / "out"
        rasterise(self.pdf(1), out)
        (out / "page-0.png").write_bytes(b"kept")
        rasterise(self.pdf(1), out)
        self.assertEqual((out / "page-0.png").read_bytes(), b"kept")

    def test_pair_pads_shorter_side(self):
        left = [{"index": 0}, {"index": 1}]
        right = [{"index": 0}, {"index": 1}, {"index": 2}]
        pairs = pair(left, right)
        self.assertEqual(len(pairs), 3)
        self.assertIsNone(pairs[2]["left"])
        self.assertEqual(pairs[2]["right"], {"index": 2})


if __name__ == "__main__":
    unittest.main()
