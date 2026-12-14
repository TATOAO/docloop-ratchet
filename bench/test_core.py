import copy
import tempfile
import threading
import time
import unittest
from pathlib import Path

from .core import Bench
from .fakes import fake_renderer
from .runner import RunError, run_local
from .store import Store
from .test_store import sample_docx

LOUPE = Path(__file__).resolve().parents[2] / "docloop-loupe" / "loupe-pixel"
FONTSET = "sha256:" + "a" * 64


class FakeRemote:
    """Stands in for Remote: runs the fake renderer locally and records Word step times."""

    def __init__(self, impl, root):
        self.impl = impl
        self.root = Path(root)
        self.options = {}
        self.fail = None
        self.sleep = 0
        self.calls = []
        self.spans = []
        self.lock = threading.Lock()

    def word_status(self):
        return {"state": "idle", "fresh": True, "word_build": "16.0.test", "fontset": FONTSET}

    def _run(self, docx, req, job, out):
        self.calls.append(job)
        if self.fail:
            raise RunError("remote failed", stderr=self.fail)
        path = self.root / f"{job}.docx"
        path.write_bytes(docx)
        req = copy.deepcopy(req)
        req["params"]["document"]["path"] = str(path)
        options = dict(self.options)
        if self.sleep:
            options["x-fake.sleep"] = self.sleep
        if options:
            req["params"]["options"] = options
        start = time.monotonic()
        try:
            return run_local(self.impl, req, out)
        finally:
            with self.lock:
                self.spans.append((start, time.monotonic()))

    def word_render(self, docx, req, job, out):
        return self._run(docx, req, job, out)

    def ensure_fonts(self, expected):
        return str(self.root)

    def ensure_impl(self, impl_dir, tree):
        return str(self.impl)

    def entry(self, impl_dir):
        return []

    def run_impl(self, win_impl, entry, docx, req, job, out):
        return self._run(docx, req, job, out)


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        impl = fake_renderer(self.root / "repo")
        self.remote = FakeRemote(impl, self.root)
        self.store = Store(self.root / "ws")
        self.bench = Bench(self.store, self.remote, {"press": impl, "loupe": LOUPE}, preview_fonts=self.root)
        self.doc = self.store.upload(sample_docx(), "a.docx")["id"]

    def tearDown(self):
        self.bench.close()
        self.tmp.cleanup()

    def wait(self, job_id, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.bench.job(job_id, "operator")
            if job["status"] in ("done", "error"):
                return job
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_render_is_cached(self):
        first = self.wait(self.bench.submit(self.doc, "v1", ["render:word"], "operator"))
        self.assertEqual(first["steps"][0]["status"], "done")
        second = self.wait(self.bench.submit(self.doc, "v1", ["render:word"], "operator"))
        self.assertEqual(second["steps"][0]["status"], "cached")
        self.assertEqual(len(self.remote.calls), 1)
        record = self.bench.latest_render(self.doc, "v1", "word", "operator")
        self.assertEqual(record["page_count"], 1)
        self.assertEqual(record["pages"][0]["width_pt"], 612)

    def test_force_renders_again_despite_cache(self):
        self.wait(self.bench.submit(self.doc, "v1", ["render:word"], "operator"))
        again = self.wait(self.bench.submit(self.doc, "v1", ["render:word"], "operator", force=True))
        self.assertEqual(again["steps"][0]["status"], "done")
        self.assertEqual(len(self.remote.calls), 2)

    def test_partial_render_keeps_warnings(self):
        self.remote.options = {"x-fake.mode": "partial"}
        job = self.wait(self.bench.submit(self.doc, "v1", ["render:press"], "operator"))
        self.assertEqual(job["status"], "done")
        record = self.bench.latest_render(self.doc, "v1", "press", "operator")
        self.assertEqual(record["status"], "partial")
        self.assertEqual(len(record["warnings"]), 1)

    def test_job_error_records_message(self):
        self.remote.fail = "worker offline"
        job = self.wait(self.bench.submit(self.doc, "v1", ["render:word", "render:press"], "operator"))
        self.assertEqual(job["status"], "error")
        self.assertIn("worker offline", job["error"])
        self.assertEqual([s["status"] for s in job["steps"]], ["error", "skipped"])

    def test_word_steps_share_one_queue(self):
        self.remote.sleep = 0.4
        other = self.store.upload(sample_docx("Another document."), "b.docx")["id"]
        jobs = [self.bench.submit(self.doc, "v1", ["render:word"], "operator"),
                self.bench.submit(other, "v1", ["render:word"], "operator")]
        for job in jobs:
            self.assertEqual(self.wait(job)["status"], "done")
        (a0, a1), (b0, b1) = sorted(self.remote.spans)
        self.assertLessEqual(a1, b0)

    def test_unknown_step_is_rejected(self):
        with self.assertRaises(ValueError):
            self.bench.submit(self.doc, "v1", ["render:nope"], "operator")

    def test_agent_cannot_submit_on_operator_document(self):
        with self.assertRaises(KeyError):
            self.bench.submit(self.doc, "v1", ["render:word"], "agent")

    @unittest.skipUnless((LOUPE / "docloop.impl.json").is_file(), "needs a docloop-loupe checkout")
    def test_compare_pairs_pages_and_reports_metrics(self):
        self.remote.options = {"x-fake.pages": 2}
        job = self.wait(self.bench.submit(self.doc, "v1", ["render:word", "render:press", "compare:word:press"],
                                          "operator"), timeout=180)
        self.assertEqual(job["status"], "done", job.get("error"))
        compare = self.bench.latest_compare(self.doc, "v1", "word", "press", "operator")
        self.assertEqual(compare["metrics"]["page_count_delta"]["value"], 0)
        self.assertEqual(len(compare["pairs"]), 2)
        self.assertEqual(compare["diffs"], [])


    @unittest.skipUnless((LOUPE / "docloop.impl.json").is_file(), "needs a docloop-loupe checkout")
    def test_compare_is_marked_stale_after_a_new_render(self):
        steps = ["render:word", "render:press", "compare:word:press"]
        self.assertEqual(self.wait(self.bench.submit(self.doc, "v1", steps, "operator"), timeout=180)["status"], "done")
        self.assertTrue(self.bench.latest_compare(self.doc, "v1", "word", "press", "operator")["current"])
        impl = self.bench.impls["press"]
        (impl / "fake.py").write_text((impl / "fake.py").read_text().replace("pages = options.get(\"x-fake.pages\", 1)",
                                                                           "pages = options.get(\"x-fake.pages\", 2)"))
        self.assertEqual(self.wait(self.bench.submit(self.doc, "v1", ["render:press"], "operator"))["status"], "done")
        self.assertFalse(self.bench.latest_compare(self.doc, "v1", "word", "press", "operator")["current"])


if __name__ == "__main__":
    unittest.main()
