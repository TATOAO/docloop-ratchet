import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from .core import Bench
from .fakes import fake_renderer
from .server import create_app
from .store import Store
from .test_core import LOUPE, FakeRemote
from .test_store import sample_docx

KEY = "k" * 48


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        impl = fake_renderer(root / "repo")
        static = root / "static"
        static.mkdir()
        (static / "index.html").write_text("<!doctype html><title>Bench</title>")
        (static / "app.js").write_text("// app")
        self.store = Store(root / "ws")
        self.bench = Bench(self.store, FakeRemote(impl, root), {"press": impl, "loupe": LOUPE}, preview_fonts=root)
        self.client = TestClient(create_app(self.bench, KEY, static))

    def tearDown(self):
        self.bench.close()
        self.tmp.cleanup()

    def upload(self, data=None, name="report.docx"):
        return self.client.post(f"/api/documents?key={KEY}",
                                files={"file": (name, data or sample_docx(), "application/octet-stream")})

    def test_requires_key(self):
        self.assertEqual(self.client.get("/").status_code, 403)
        self.assertEqual(self.client.get("/api/documents").status_code, 403)
        self.assertEqual(self.client.get("/?key=wrong").status_code, 403)
        ok = self.client.get(f"/?key={KEY}")
        self.assertEqual(ok.status_code, 200)
        self.assertIn("bench_key", ok.cookies)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)  # the cookie alone is enough

    def test_upload_and_list(self):
        response = self.upload()
        self.assertEqual(response.status_code, 200)
        doc = response.json()
        listed = self.client.get(f"/api/documents?key={KEY}").json()["documents"]
        self.assertEqual([d["id"] for d in listed], [doc["id"]])
        detail = self.client.get(f"/api/documents/{doc['id']}?key={KEY}").json()
        self.assertEqual([v["id"] for v in detail["versions"]], ["v1"])
        self.assertEqual(detail["title"], "report.docx")

    def test_upload_rejects_non_docx_with_400(self):
        response = self.upload(b"not a docx", "notes.txt")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Not a DOCX", response.json()["error"])

    def test_files_cannot_escape_document_dir(self):
        doc = self.upload().json()["id"]
        for path in ("..%2F..%2F.key", "../doc.json", "%2e%2e/%2e%2e/x"):
            self.assertIn(self.client.get(f"/api/files/{doc}/{path}?key={KEY}").status_code, (400, 403, 404))
        self.assertEqual(self.client.get(f"/api/files/{doc}/doc.json?key={KEY}").status_code, 200)

    def test_unknown_document_is_404(self):
        self.assertEqual(self.client.get(f"/api/documents/{'0' * 64}?key={KEY}").status_code, 404)

    def test_submit_job_and_poll(self):
        doc = self.upload().json()["id"]
        response = self.client.post(f"/api/documents/{doc}/versions/v1/jobs?key={KEY}",
                                    json={"steps": ["render:word"]})
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job"]
        for _ in range(200):
            job = self.client.get(f"/api/jobs/{job_id}?key={KEY}").json()
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        self.assertEqual(job["status"], "done")
        render = self.client.get(f"/api/documents/{doc}/versions/v1/renders/word?key={KEY}").json()
        self.assertEqual(render["page_count"], 1)
        png = self.client.get(f"/api/files/{doc}/{render['pages'][0]['png']}?key={KEY}")
        self.assertEqual(png.headers["content-type"], "image/png")
        jobs = self.client.get(f"/api/documents/{doc}/jobs?key={KEY}").json()["jobs"]
        self.assertEqual(jobs[0]["id"], job_id)

    def poll(self, job_id):
        for _ in range(200):
            job = self.client.get(f"/api/jobs/{job_id}?key={KEY}").json()
            if job["status"] in ("done", "error"):
                return job
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_force_renders_again(self):
        doc = self.upload().json()["id"]
        url = f"/api/documents/{doc}/versions/v1/jobs?key={KEY}"
        self.poll(self.client.post(url, json={"steps": ["render:word"]}).json()["job"])
        again = self.poll(self.client.post(url, json={"steps": ["render:word"], "force": True}).json()["job"])
        self.assertEqual(again["steps"][0]["status"], "done")

    def test_bad_steps_are_400(self):
        doc = self.upload().json()["id"]
        response = self.client.post(f"/api/documents/{doc}/versions/v1/jobs?key={KEY}", json={"steps": ["x"]})
        self.assertEqual(response.status_code, 400)

    def test_missing_render_is_null(self):
        doc = self.upload().json()["id"]
        response = self.client.get(f"/api/documents/{doc}/versions/v1/renders/press?key={KEY}")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json())


if __name__ == "__main__":
    unittest.main()
