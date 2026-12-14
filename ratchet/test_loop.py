"""Offline contract checks. No reference host, external renderers or binary fixtures."""

import io
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from .protocol import BatchError, artifact, digest, fontset, read, sha256, validate, write
from .reference import capture, load_jobs, load_references
from .run import check_baseline, check_report, evaluate
from .sample import sample


class Stub:
    """Test doubles exercise orchestration, never participate in a real evaluation."""

    def __init__(self, root, interface, role):
        self.identity = {"impl": root.name, "commit": "f" * 40}
        self.interface, self.role = interface, role

    def call(self, directory, params):
        directory.mkdir(parents=True)
        prov = dict(self.identity, version="1", interface=self.interface + "/1")
        if self.interface == "renderer":
            doc = params["document"]["sha256"]
            prov.update(inputs={"document": "sha256:" + doc}, fontset="sha256:" + "0" * 64,
                        host={"reference_build": "test-1", "export_settings": {"pdf": True}})
            if self.role == "candidate":
                prov["fontset"] = params["fontset"]["id"]
            data = (doc + self.role).encode()
            (directory / "document.pdf").write_bytes(data)
            result = {"pdf": {"path": "document.pdf", "sha256": digest(data)},
                      "page_count": 1, "view": params["view"]}
        else:
            report = {
                "schema": "docloop.diff/1", "mode": "render", "view": params["left"]["view"],
                "left": {"sha256": params["left"]["pdf"]["sha256"], "page_count": 1},
                "right": {"sha256": params["right"]["pdf"]["sha256"], "page_count": 1},
                "metrics": {"pixel_diff_ratio": {"value": 0.1}, "page_count_delta": {"value": 0},
                            "visual_region_count": {"value": 1}},
                "first_divergence": "d1",
                "diffs": [{"id": "d1", "kind": "visual.region", "level": 4, "severity": 0.3,
                           "confidence": 1, "features": ["w:rFonts"]}],
            }
            write(directory / "report.json", report)
            result = {"report": {"path": "report.json", "sha256": sha256(directory / "report.json")}}
        response = {"schema": "docloop.response/1", "id": "test", "status": "ok",
                    "provenance": prov, "result": result}
        write(directory / "response.json", response)
        return response


class RenderLoop(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(redirect_stdout(io.StringIO()))
        for name in ("reference", "run"):
            self.enterContext(patch(f"ratchet.{name}.Implementation", Stub))
        sample(self.root / "data")
        self.args = Namespace(corpus=self.root / "data/corpus.json", references=self.root / "snapshot",
                              renderer=Path("ref"), subject=Path("subject"), comparator=Path("comparator"),
                              fonts=self.root / "fonts", baseline=None, out=self.root / "snapshot")
        self.args.fonts.mkdir()
        (self.args.fonts / "test.ttf").write_bytes(b"test")
        capture(self.args)
        self.args.out = self.root / "baseline"

    def test_repeat_and_compare(self):
        sample(self.root / "repeated")
        self.assertEqual(sha256(self.args.corpus), sha256(self.root / "repeated/corpus.json"))
        self.assertEqual(evaluate(self.args), 0)
        self.args.baseline = self.args.out / "run.json"
        previous = read(self.args.baseline)
        validate("loop", "Run", previous)
        self.assertTrue(previous["summary"]["advisory"])
        self.assertFalse(previous["summary"]["fontsets_match"])
        self.assertEqual(previous["summary"]["first_divergences"], {"visual.region": 3})
        self.assertEqual(previous["cases"][0]["first_divergence"]["features"], ["w:rFonts"])
        self.args.out = self.root / "next"
        self.assertEqual(evaluate(self.args), 0)
        record = read(self.args.out / "run.json")
        self.assertEqual(record["summary"]["baseline"], previous["id"])
        self.assertEqual(len(record["summary"]["changes"]), 3)
        for row in record["summary"]["changes"]:
            self.assertFalse(any(row["delta"].values()))

    def test_baseline_compatibility_and_nonzero_delta(self):
        evaluate(self.args)
        self.args.baseline = self.args.out / "run.json"
        current = read(self.args.baseline)
        for field in ("fontset", "judges", "reference", "corpus", "cases", "subject"):
            previous = deepcopy(current)
            if field == "fontset":
                previous[field] = "sha256:" + "a" * 64
            elif field == "judges":
                previous[field][0]["commit"] = "1" * 40
            elif field == "cases":
                previous[field].pop()
            elif field == "corpus":
                previous[field]["sha256"] = "b" * 64
            else:
                previous[field]["impl"] = "different"
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_baseline(previous, current)
        for key, value in [("page_count_delta", 0.5), ("visual_region_count", -1), ("pixel_diff_ratio", 2)]:
            previous = deepcopy(current)
            previous["cases"][0]["metrics"]["comparator"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_baseline(previous, current)
        current["subject"]["commit"] = "a" * 40
        current["cases"][0]["metrics"]["comparator"]["pixel_diff_ratio"] = 0.2
        write(self.args.baseline, current)
        self.args.out = self.root / "next"
        evaluate(self.args)
        changes = read(self.args.out / "run.json")["summary"]["changes"]
        self.assertAlmostEqual(changes[0]["delta"]["pixel_diff_ratio"], -0.1)

    def test_error_prevents_summary(self):
        original = Stub.call

        def fail_first(instance, directory, params):
            if instance.interface == "comparator" and directory.parent.name == "0000":
                raise BatchError({"code": "timeout", "message": "test"})
            return original(instance, directory, params)

        with patch.object(Stub, "call", fail_first):
            self.assertEqual(evaluate(self.args), 1)
        record = read(self.args.out / "run.json")
        self.assertEqual(record["summary"]["counts"], {"error": 1, "ok": 2})
        self.assertNotIn("train", record["summary"])
        self.assertEqual(record["cases"][0]["error"]["code"], "timeout")

    def test_reference_and_input_integrity(self):
        corpus, jobs = load_jobs(self.args.corpus)
        refs = load_references(self.args.references, corpus, jobs)
        path = Path(refs[0].side["pdf"]["path"])
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "artifact hash"):
            load_references(self.args.references, corpus, jobs)
        jobs[0].document.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "document hash"):
            load_jobs(self.args.corpus)

    def test_paths_and_font_manifest(self):
        for path in ("../input.pdf", "..\\out", "C:\\other.pdf", "/elsewhere"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                artifact(self.root, {"path": path})
        write(self.args.fonts / "fontset.json", {"schema": "docloop.fontset/1", "id": fontset(self.args.fonts),
              "files": [{"file": "test.ttf", "sha256": digest(b"test")}]})
        fontset(self.args.fonts)
        (self.args.fonts / "test.ttf").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "fontset manifest"):
            fontset(self.args.fonts)

    def test_view_and_reference_metadata(self):
        corpus, jobs = load_jobs(self.args.corpus)
        index = read(self.args.references / "index.json")
        path = self.args.references / index["entries"][0]["path"] / "response.json"
        original = read(path)
        for key in ("view", "export_settings", "fontset", "commit"):
            item = deepcopy(original)
            if key == "view":
                item["result"]["view"]["revisions"] = "original"
            elif key == "export_settings":
                item["provenance"]["host"][key] = {"pdf": False}
            else:
                item["provenance"][key] = "a" * 40 if key == "commit" else "sha256:" + "c" * 64
            write(path, item)
            index["entries"][0]["sha256"] = sha256(path)
            write(self.args.references / "index.json", index)
            with self.subTest(key=key), self.assertRaises(ValueError):
                load_references(self.args.references, corpus, jobs)

    def test_reject_inconsistent_report(self):
        evaluate(self.args)
        original = read(self.args.out / "cases/0000/comparison/report.json")
        sides = [{"pdf": original[k], "view": original["view"]} for k in ("left", "right")]
        for key, value in [("first_divergence", "d2"), ("left", {"sha256": "0" * 64}),
                           ("right", {**original["right"], "page_count": 2})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_report({**original, key: value}, *sides, 1, 1)

    def test_reject_private_before_reading_inputs(self):
        manifest = read(self.args.corpus)
        manifest["cases"][0]["redistributable"] = False
        write(self.args.corpus, manifest)
        with self.assertRaisesRegex(ValueError, "public"):
            load_jobs(self.args.corpus)
