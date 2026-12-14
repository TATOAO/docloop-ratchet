import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from .fakes import FakeSSH, fake_renderer
from .remote import Remote
from .runner import RunError, request, tree_state

WIN = r"C:\dev\docloop"


def tar_gz(files):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, payload in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return data.getvalue()


def names(payload):
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        return sorted(m.name for m in archive.getmembers() if m.isfile())


class RemoteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ssh = FakeSSH(self.root / "ssh")
        self.remote = Remote("new_spark", WIN, self.root / "control", ssh=self.ssh.argv)

    def tearDown(self):
        self.tmp.cleanup()

    def commands(self):
        return [c["command"] for c in self.ssh.calls()]

    def test_send_builds_tar_and_extract_command(self):
        self.remote.send({"doc.docx": b"PK", "request.json": b"{}"}, WIN + r"\var\bench\jobs\j1")
        call, = self.ssh.calls()
        self.assertIn(r"tar -xzf - -C C:\dev\docloop\var\bench\jobs\j1", call["command"])
        self.assertEqual(names(call["stdin"]), ["doc.docx", "request.json"])

    def test_cmd_failure_raises_with_stderr(self):
        self.ssh.on("", exit=255, stderr="ssh: connect to host: Connection refused")
        with self.assertRaises(RunError) as caught:
            self.remote.cmd("echo hi")
        self.assertEqual(caught.exception.details["exit"], 255)
        self.assertIn("Connection refused", caught.exception.details["stderr"])

    def test_word_status_rejects_stale_worker(self):
        # The real shim exits 1 and prints the state on stdout when the worker is not fresh.
        self.ssh.on("word-win.exe status", json.dumps({"state": "idle", "fresh": False}).encode(), exit=1)
        with self.assertRaises(RunError) as caught:
            self.remote.word_status()
        self.assertIn("not ready", str(caught.exception))
        self.assertIn("fresh False", str(caught.exception))

    def test_word_status_reports_stopped_worker(self):
        self.ssh.on("word-win.exe status", b'{"running": false}', exit=1)
        with self.assertRaises(RunError) as caught:
            self.remote.word_status()
        self.assertIn("not running", str(caught.exception))

    def test_word_status_reports_lost_connection(self):
        self.ssh.on("word-win.exe status", exit=255, stderr="ssh: connect to host: Connection timed out")
        with self.assertRaises(RunError) as caught:
            self.remote.word_status()
        self.assertIn("Connection timed out", caught.exception.describe())

    def test_word_status_accepts_fresh_worker(self):
        status = {"state": "idle", "fresh": True, "word_build": "16.0.1", "fontset": "sha256:" + "a" * 64}
        self.ssh.on("word-win.exe status", json.dumps(status).encode())
        self.assertEqual(self.remote.word_status()["word_build"], "16.0.1")

    def test_word_render_cleans_job_dir_on_failure(self):
        self.ssh.on("word-win.exe run", exit=1, stderr="worker offline")
        self.ssh.on("tar -czf", exit=1, stderr="no such directory")
        params = {"document": {"path": "doc.docx"}, "outputs": ["pdf"],
                  "view": {"revisions": "final", "comments": False}}
        req = request("renderer", "render", params)
        with self.assertRaises(RunError) as caught:
            self.remote.word_render(b"PK", req, "j2", self.root / "out")
        self.assertIn("worker offline", caught.exception.describe())
        self.assertTrue(any("rmdir /s /q" in c and r"jobs\j2" in c for c in self.commands()))

    def test_word_render_fetches_response(self):
        params = {"document": {"path": "doc.docx"}, "outputs": ["pdf"],
                  "view": {"revisions": "final", "comments": False}}
        req = request("renderer", "render", params)
        response = {"schema": "docloop.response/1", "id": req["id"], "status": "ok",
                    "result": {"pdf": {"path": "document.pdf", "sha256": "0" * 64}, "page_count": 1,
                               "view": {"revisions": "final", "comments": False}},
                    "warnings": [], "error": None,
                    "provenance": {"impl": "word-win", "version": "0.1.0", "commit": "a" * 40, "interface": "renderer/1",
                                   "host": {"platform": "windows-arm64"}, "fontset": "sha256:" + "0" * 64,
                                   "inputs": {}, "started_at": "2026-12-14T00:00:00Z", "duration_ms": 1}}
        self.ssh.on("tar -czf", tar_gz({"response.json": json.dumps(response).encode(), "document.pdf": b"%PDF"}))
        got = self.remote.word_render(b"PK", req, "j3", self.root / "out")
        self.assertEqual(got["status"], "ok")
        self.assertEqual((self.root / "out" / "document.pdf").read_bytes(), b"%PDF")

    def test_ensure_impl_skips_when_present(self):
        impl = fake_renderer(self.root / "repo")
        self.ssh.on(".bench-ready", b"present\r\n")
        path = self.remote.ensure_impl(impl, tree_state(impl))
        self.assertTrue(path.endswith(r"\fake-impl"))
        self.assertEqual(len(self.ssh.calls()), 1)

    def test_ensure_impl_ships_bundle_and_overlay(self):
        impl = fake_renderer(self.root / "repo")
        (impl / "fake.py").write_text((impl / "fake.py").read_text() + "\n# local edit\n")
        (impl / "extra.py").write_text("x = 1\n")
        self.ssh.on(".bench-ready", b"missing\r\n")
        self.remote.ensure_impl(impl, tree_state(impl))
        sent = [c for c in self.ssh.calls() if "tar -xzf" in c["command"]]
        self.assertEqual(len(sent), 1)
        self.assertEqual(names(sent[0]["stdin"]), ["overlay.tar", "repo.bundle"])
        with tarfile.open(fileobj=io.BytesIO(sent[0]["stdin"]), mode="r:gz") as outer:
            overlay = outer.extractfile("overlay.tar").read()
        with tarfile.open(fileobj=io.BytesIO(overlay)) as inner:
            self.assertEqual(sorted(inner.getnames()), ["fake-impl/extra.py", "fake-impl/fake.py"])
        self.assertTrue(any(" clone " in c and "uv sync --locked --offline" in c for c in self.commands()))


    def test_ensure_impl_removes_deleted_files(self):
        impl = fake_renderer(self.root / "repo")
        (impl / "gone.py").write_text("x = 1\n")
        import subprocess
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(impl)]
        subprocess.run([*git, "add", "gone.py"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "add"], check=True)
        (impl / "gone.py").unlink()
        self.ssh.on(".bench-ready", b"missing\r\n")
        self.remote.ensure_impl(impl, tree_state(impl))
        setup = next(c for c in self.commands() if " clone " in c)
        self.assertIn('del /f /q "', setup)
        self.assertIn(r"fake-impl\gone.py", setup)


    def test_ensure_impl_keeps_only_the_newest_trees(self):
        impl = fake_renderer(self.root / "repo")
        self.ssh.on(".bench-ready", b"missing\r\n")
        listing = "\r\n".join(f"repo-{i:012d}" for i in range(7)) + "\r\nother-000000000000\r\n"
        self.ssh.on("dir /b /ad /o-d", listing.encode())
        self.remote.ensure_impl(impl, tree_state(impl))
        removed = [c for c in self.commands() if c.startswith("if exist") and "rmdir" in c and r"\impl\repo-" in c]
        # five kept in all: the tree just shipped plus the four newest before it
        for i in (4, 5, 6):
            self.assertTrue(any(f"repo-{i:012d}" in c for c in removed), i)
        self.assertFalse(any("repo-000000000003" in c for c in removed))
        self.assertFalse(any("other-" in c for c in self.commands() if "rmdir" in c))


if __name__ == "__main__":
    unittest.main()
