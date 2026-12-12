"""Exercise evidence validation independently of installed implementations."""

import io
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from .audit import audit
from .iteration import evidence, run, verify
from .protocol import canonical, digest, read, sha256, write
from .reference import capture
from .sample import sample
from .test_loop import Stub


class LoggedBatch(Stub):
    """Match protocol logging and provenance on disk, using synthetic documents."""

    def call(self, directory, params):
        data = super().call(directory, params)
        method = "render" if self.interface == "renderer" else "compare"
        key = digest(canonical(params).encode())
        write(directory.with_suffix(".json"), dict(schema="docloop.request/1", id=key, params=params,
              interface=self.interface, method=method, deadline_ms=120000))
        data["id"] = key
        prov = data["provenance"]
        prov.setdefault("host", {})["platform"] = "linux-arm64"
        if method == "compare":
            prov["inputs"] = {side: "sha256:" + params[side]["pdf"]["sha256"] for side in ("left", "right")}
        write(directory / "response.json", data)
        return data


class AuditTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(redirect_stdout(io.StringIO()))
        for module in ("reference", "run", "audit"):
            self.enterContext(patch(f"ratchet.{module}.Implementation", LoggedBatch))
        root = Path(tmp)
        sample(root / "data")
        self.args = Namespace(corpus=root / "data/corpus.json", references=root / "cache",
                              renderer=Path("ref"), subject=Path("subject"), comparator=Path("cmp"),
                              fonts=root / "fonts", baseline=None, out=root / "cache")
        self.args.fonts.mkdir()
        (self.args.fonts / "font.ttf").write_bytes(b"test")
        capture(self.args)
        self.base = self.args.out = root / "base"
        self.assertEqual(run(self.args), 0)
        self.args.baseline = self.base / "run.json"
        self.args.out = root / "experiment"
        self.row = self.base / "cases/0000"

    def audit(self):
        audit(self.args.baseline, self.args.corpus, self.args.references, rescore=self.args.comparator)

    def test_replay_and_fingerprint(self):
        self.assertEqual(run(self.args), 0)
        data = read(self.args.out / "iteration.json")
        self.assertEqual(data["baseline"]["sha256"], sha256(self.args.baseline))
        self.assertEqual(data["candidate"]["sha256"], sha256(self.args.out / "run.json"))
        self.assertTrue(all(r["pixel_change"] == r["page_error_change"] == 0 for r in data["cases"]))
        self.assertIn("Advisory", (self.args.out / "review.md").read_text(encoding="utf8"))

    def test_inconsistent_delta(self):
        self.assertEqual(run(self.args), 0)
        current = read(self.args.out / "run.json")
        current["summary"]["changes"][0]["delta"]["pixel_diff_ratio"] = 0.6
        with self.assertRaisesRegex(ValueError, "inconsistent run deltas"):
            evidence(read(self.args.baseline), current, {}, "a" * 64, "b" * 64)

    def test_verify_without_renderer_or_fonts(self):
        self.assertEqual(run(self.args), 0)
        self.args.record = self.args.out / "run.json"
        del self.args.fonts, self.args.subject
        self.assertEqual(verify(self.args), 0)
        path = self.args.out / "iteration.json"
        data = read(path)
        data["cases"][1]["pixel_change"] = 0.1
        write(path, data)
        with self.assertRaisesRegex(ValueError, "saved comparison changed"):
            verify(self.args)

    def test_same_commit_drift(self):
        original = LoggedBatch.call

        def drift(batch, directory, params):
            response = original(batch, directory, params)
            if batch.interface == "renderer":
                # Internally consistent hashes and metrics can still conceal a drift.
                path = directory / "document.pdf"
                path.write_bytes(path.read_bytes() + b" drift")
                response["result"]["pdf"]["sha256"] = sha256(path)
                write(directory / "response.json", response)
            return response

        with patch.object(LoggedBatch, "call", drift), self.assertRaisesRegex(ValueError, "deterministic"):
            run(self.args)
        self.assertFalse((self.args.out / "iteration.json").exists())

    def test_forged_run(self):
        for keys, value in [(("cases", 0, "metrics", "cmp", "pixel_diff_ratio"), 0.9),
                            (("cases", 0, "status"), "partial"),
                            (("cases", 0, "artifacts"), "../outside"),
                            (("subject", "commit"), "b" * 40),
                            (("summary", "fontsets_match"), True),
                            (("summary", "train", "pixel_diff_ratio"), 0.0)]:
            record = read(self.args.baseline)
            prior = self.args.baseline.read_bytes()
            field = record
            for key in keys[:-1]:
                field = field[key]
            field[keys[-1]] = value
            write(self.args.baseline, record)
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                self.audit()
            self.args.baseline.write_bytes(prior)

    def test_changed_pdf(self):
        (self.row / "subject/document.pdf").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "artifact hash"):
            self.audit()

    def test_changed_request(self):
        path = self.row / "comparison.json"
        request = read(path)
        request["params"]["dpi"] = 96
        request["id"] = digest(canonical(request["params"]).encode())
        write(path, request)
        with self.assertRaisesRegex(ValueError, "parameters differ"):
            self.audit()

    def test_forged_report_and_hash(self):
        directory = self.row / "comparison"
        report = read(directory / "report.json")
        report["metrics"]["pixel_diff_ratio"]["value"] = 0.8
        write(directory / "report.json", report)
        response = read(directory / "response.json")
        response["result"]["report"]["sha256"] = sha256(directory / "report.json")
        write(directory / "response.json", response)
        with self.assertRaisesRegex(ValueError, "did not reproduce"):
            self.audit()

    def test_changed_platform(self):
        path = self.row / "subject/response.json"
        response = read(path)
        response["provenance"]["host"]["platform"] = "windows-arm64"
        write(path, response)
        with self.assertRaisesRegex(ValueError, "mixed platforms"):
            self.audit()
