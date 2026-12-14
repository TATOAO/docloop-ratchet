import tempfile
import unittest
from pathlib import Path

from ratchet.sample import paragraph, store_document

from .fakes import fake_renderer
from .runner import RunError, request, run_local, tree_state


def render_params(docx, **options):
    params = {"document": {"path": str(docx)}, "outputs": ["pdf"],
              "view": {"revisions": "final", "comments": False}}
    if options:
        params["options"] = {f"x-fake.{k}": v for k, v in options.items()}
    return params


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.impl = fake_renderer(self.root / "repo")
        sha, _ = store_document(self.root, paragraph("Hello"))
        self.docx = self.root / f"{sha}.docx"

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_tree_key_is_commit(self):
        tree = tree_state(self.impl)
        self.assertFalse(tree.dirty)
        self.assertEqual(tree.tree, tree.commit)
        self.assertEqual(len(tree.commit), 40)

    def test_dirty_tree_changes_key(self):
        clean = tree_state(self.impl)
        (self.impl / "fake.py").write_text((self.impl / "fake.py").read_text() + "\n# edit\n")
        edited = tree_state(self.impl)
        self.assertTrue(edited.dirty)
        self.assertNotEqual(edited.tree, clean.tree)
        self.assertTrue(edited.tree.startswith(clean.commit + "+"))
        (self.impl / "new.py").write_text("x = 1\n")
        untracked = tree_state(self.impl)
        self.assertNotEqual(untracked.tree, edited.tree)

    def test_run_local_returns_validated_response(self):
        req = request("renderer", "render", render_params(self.docx))
        response = run_local(self.impl, req, self.root / "out")
        self.assertEqual(response["status"], "ok")
        self.assertTrue((self.root / "out" / "document.pdf").is_file())
        self.assertTrue((self.root / "out.json").is_file())

    def test_run_local_raises_with_stderr_on_crash(self):
        req = request("renderer", "render", render_params(self.docx, mode="crash"))
        with self.assertRaises(RunError) as caught:
            run_local(self.impl, req, self.root / "out")
        self.assertIn("boom", caught.exception.details["stderr"])
        self.assertEqual(caught.exception.details["exit"], 3)


if __name__ == "__main__":
    unittest.main()
