"""Test helpers: a throwaway renderer implementation in its own git repository. Not used at run time."""

import json
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

FAKE = dedent('''
    import hashlib, json, sys, time
    from pathlib import Path

    MANIFEST = json.loads((Path(__file__).parent / "docloop.impl.json").read_text())

    def pdf(path, pages):
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument.new()
        for _ in range(pages):
            doc.new_page(612, 792)
        doc.save(str(path))

    def main():
        if sys.argv[1] == "describe":
            print(json.dumps(MANIFEST))
            return 0
        req = json.loads(Path(sys.argv[sys.argv.index("--request") + 1]).read_text())
        out = Path(sys.argv[sys.argv.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        params = req["params"]
        options = params.get("options", {})
        mode = options.get("x-fake.mode", "ok")
        if mode == "crash":
            sys.stderr.write("boom: the fake renderer crashed\\n")
            return 3
        time.sleep(options.get("x-fake.sleep", 0))
        pages = options.get("x-fake.pages", 1)
        pdf(out / "document.pdf", pages)
        sha = hashlib.sha256((out / "document.pdf").read_bytes()).hexdigest()
        warnings = []
        if mode == "partial":
            warnings.append({"code": "unsupported_feature", "feature": "w:tbl", "count": 1})
        doc = Path(params["document"]["path"])
        response = {
            "schema": "docloop.response/1", "id": req["id"], "status": "partial" if warnings else "ok",
            "result": {"pdf": {"path": "document.pdf", "sha256": sha}, "page_count": pages,
                       "view": params.get("view", {"revisions": "final", "comments": False})},
            "warnings": warnings, "error": None,
            "provenance": {"impl": "fake", "version": "0.1.0", "commit": "0" * 40, "interface": "renderer/1",
                           "host": {"platform": "linux-x64"},
                           "fontset": params.get("fontset", {}).get("id", "sha256:" + "0" * 64),
                           "inputs": {"document": "sha256:" + hashlib.sha256(doc.read_bytes()).hexdigest()},
                           "started_at": "2026-12-14T00:00:00Z", "duration_ms": 1}}
        (out / "response.json").write_text(json.dumps(response))
        return 0

    raise SystemExit(main())
''')


def fake_renderer(root):
    """Create a git repository with a fake renderer at root/fake-impl and return the implementation dir."""
    repo = Path(root)
    impl = repo / "fake-impl"
    impl.mkdir(parents=True)
    manifest = {
        "schema": "docloop.impl/1", "id": "fake", "version": "0.1.0", "role": "candidate",
        "implements": {"renderer": "1"},
        "entry": {"run": [sys.executable, "-B", "fake.py"]},
        "capabilities": {"renderer": {"outputs": ["pdf"], "max_layout_level": 0,
                                      "views": {"revisions": ["final"], "comments": False}}},
        "determinism": {"deterministic": True},
        "requirements": {"platforms": ["windows-arm64", "linux-x64"], "network": False},
        "license": "Apache-2.0",
    }
    (impl / "docloop.impl.json").write_text(json.dumps(manifest, indent=2))
    (impl / "fake.py").write_text(FAKE)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "-C", str(repo), "add", "."], check=True)
    subprocess.run([*git, "-C", str(repo), "commit", "-q", "-m", "fake"], check=True)
    return impl


FAKE_SSH = dedent('''
    import base64, json, sys
    from pathlib import Path

    state = Path(sys.argv[1])
    command = sys.argv[-1]
    data = sys.stdin.buffer.read()
    rules = json.loads((state / "rules.json").read_text())
    with (state / "calls.jsonl").open("a") as log:
        log.write(json.dumps({"command": command, "stdin": base64.b64encode(data).decode()}) + "\\n")
    for rule in rules:
        if rule["match"] in command:
            sys.stdout.buffer.write(base64.b64decode(rule.get("stdout", "")))
            sys.stderr.write(rule.get("stderr", ""))
            raise SystemExit(rule.get("exit", 0))
''')


class FakeSSH:
    """An ssh stand-in that records each remote command and answers from rules (first match wins)."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "fake_ssh.py").write_text(FAKE_SSH)
        self.rules = []
        self.save()

    def on(self, match, stdout=b"", exit=0, stderr=""):
        import base64
        self.rules.append({"match": match, "stdout": base64.b64encode(stdout).decode(), "exit": exit,
                           "stderr": stderr})
        self.save()

    def save(self):
        (self.root / "rules.json").write_text(json.dumps(self.rules))

    @property
    def argv(self):
        return [sys.executable, str(self.root / "fake_ssh.py"), str(self.root)]

    def calls(self):
        import base64
        path = self.root / "calls.jsonl"
        if not path.exists():
            return []
        return [{"command": c["command"], "stdin": base64.b64decode(c["stdin"])}
                for c in map(json.loads, path.read_text().splitlines())]
