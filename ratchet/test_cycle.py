"""Exercise local selection with an external test double and synthetic run data."""

import io
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from .cycle import cycle, decide, validate_gate
from .iteration import run
from .protocol import fontset, read, sha256, write
from .reference import capture
from .sample import sample
from .test_audit import LoggedBatch

# Dispatch externally selected test outcomes. The double defines no scoring criteria.
SCRIPT = """
import json, os, sys
data = json.load(sys.stdin)
print(json.dumps(dict(schema='docloop.gate/1', baseline=data['baseline']['id'],
                      candidate=data['candidate']['id'], decision=os.environ['TEST_OUTCOME'],
                      policy={'id':'advisory-test','version':'1'}, reasons=['Protocol test'],
                      decided_by='policy', decided_at='2000-01-01T00:00:00Z')))
"""


class CycleTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(redirect_stdout(io.StringIO()))
        self.root = root = Path(root)
        self.state = root / "active.json"
        sample(root / "data")
        self.args = Namespace(corpus=root / "data/corpus.json", references=root / "capture",
                              renderer=Path("ref"), subject=Path("subject"), comparator=Path("cmp"),
                              workspace=root, fonts=root / "fonts", policy=root / "test script.py",
                              baseline=None, out=root / "capture")
        self.args.fonts.mkdir()
        (self.args.fonts / "font.ttf").write_bytes(b"test input")
        self.args.policy.write_text(SCRIPT, encoding="utf-8")
        expected = fontset(self.args.fonts)

        class TestBatch(LoggedBatch):
            def call(self, directory, params):
                response = super().call(directory, params)
                if self.role == "reference":
                    response["provenance"]["fontset"] = expected
                    write(directory / "response.json", response)
                return response

        for module in ("reference", "run", "audit"):
            self.enterContext(patch(f"ratchet.{module}.Implementation", TestBatch))
        capture(self.args)
        self.args.out = root / "baseline"
        self.assertEqual(run(self.args), 0)
        self.initial = self.args.out / "run.json"
        self.original = self.initial.read_bytes()

    def step(self, decision):
        with patch.dict("os.environ", TEST_OUTCOME=decision):
            return cycle(self.args)

    def test_chain(self):
        self.assertEqual(self.step("reject"), 3)
        self.assertEqual(read(self.state)["run"], "baseline/run.json")
        self.assertEqual(self.step("accept"), 0)
        selected = read(self.state)
        self.assertEqual(selected["sha256"], sha256(self.args.out / "run.json"))
        self.assertEqual(selected["id"], read(self.args.out / "gate.json")["candidate"])
        self.assertEqual(self.step("reject"), 3)
        self.assertEqual(read(self.args.out / "gate.json")["baseline"], selected["id"])
        self.assertEqual(read(self.state), selected)
        self.assertEqual(self.initial.read_bytes(), self.original)

    def test_invalid_decision(self):
        with self.assertRaises(ValueError):
            self.step("unknown")
        self.assertFalse(self.state.exists())
        self.assertFalse((self.root / ".cycle.lock").exists())
        self.assertFalse((self.args.out / "gate.json").exists())

    def test_changed_selection_evidence(self):
        self.assertEqual(self.step("accept"), 0)
        before = self.state.read_bytes()
        for name in ("iteration.json", "gate.json", "selection.json"):
            path = self.args.out / name
            original = path.read_bytes()
            write(path, {})
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "selection evidence changed"):
                self.step("reject")
            self.assertEqual(self.state.read_bytes(), before)
            path.write_bytes(original)

    def test_changed_measurement_during_decision(self):
        def edited(*args):
            result = decide(*args)
            write(self.args.out / "iteration.json", {})
            return result

        with patch("ratchet.cycle.decide", edited), self.assertRaisesRegex(ValueError, "evidence changed"):
            self.step("accept")
        self.assertFalse(self.state.exists())

    def test_invalid_gate_content(self):
        self.assertEqual(self.step("accept"), 0)
        data = read(self.args.out / "iteration.json")
        gate = read(self.args.out / "gate.json")
        regression = {"case": data["cases"][0]["case"], "metric": "pixel_diff_ratio", "before": 0, "after": 1}
        for wrong in ({"candidate": gate["baseline"]}, {"baseline": "unknown"},
                      {"policy": {"id": "official", "version": "1"}}, {"decided_by": "human:someone"},
                      {"reasons": [" "]}, {"decided_at": "2026-01-01"}, {"regressions": [regression]}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                validate_gate({**gate, **wrong}, data)
        data["reference_fontset"] = "sha256:" + "a" * 64
        with self.assertRaisesRegex(ValueError, "unmatched fontsets"):
            validate_gate(gate, data)

    def test_error_keeps_active_run(self):
        self.assertEqual(self.step("accept"), 0)
        before = self.state.read_bytes()
        with patch("ratchet.cycle.measure", return_value=(1, None)), patch("ratchet.cycle.decide") as mock:
            self.assertEqual(self.step("accept"), 1)
            mock.assert_not_called()
        self.assertEqual(self.state.read_bytes(), before)
        self.assertFalse((self.root / ".cycle.lock").exists())

    def test_changed_policy_or_run(self):
        self.step("reject")
        before = self.state.read_bytes()
        self.args.policy.write_text(SCRIPT + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "policy changed"):
            self.step("accept")
        self.args.policy.write_text(SCRIPT, encoding="utf-8")
        self.initial.write_bytes(self.original + b"\n")
        with self.assertRaisesRegex(ValueError, "active run changed"):
            self.step("accept")
        self.assertEqual(self.state.read_bytes(), before)

    def test_concurrent_cycle(self):
        lock = self.root / ".cycle.lock"
        lock.touch()
        with self.assertRaises(FileExistsError):
            self.step("accept")
        self.assertTrue(lock.exists())
        self.assertFalse(self.state.exists())
