"""Run Word and candidate implementations on the reference host over SSH.

Word is reached only through the installed word-win shim. Candidates are shipped as a git bundle
plus an overlay of their uncommitted files, so uncommitted changes run there too.
"""

import io
import json
import subprocess
import tarfile
from pathlib import Path

from ratchet.protocol import digest

from .runner import TAIL, RunError, check_response, git, manifest

FONTS_SCRIPT = Path(__file__).with_name("remote_fonts.py")
KEEP_TREES = 5  # shipped implementation trees kept per repository on the host


def tar_bytes(files, gzip=True):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz" if gzip else "w") as archive:
        for name, payload in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(payload))
    return data.getvalue()


class Remote:
    def __init__(self, target, win_root, control_dir, ssh=None):
        self.target = target
        self.win_root = win_root.rstrip("\\")
        self.base = self.win_root + r"\var\bench"
        control_dir = Path(control_dir)
        control_dir.mkdir(parents=True, exist_ok=True)
        self.ssh = ssh or ["ssh", "-o", "ControlMaster=auto", "-o", "ControlPersist=300",
                           "-o", f"ControlPath={control_dir}/%C", "-o", "RemoteCommand=none",
                           "-o", "RequestTTY=no", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20",
                           "-o", "ServerAliveInterval=20", target]
        self.word_win = self.win_root + r"\spec\impls\word-win\.venv\Scripts\word-win.exe"
        self.python = self.win_root + r"\spec\impls\word-win\.venv\Scripts\python.exe"

    # Transport

    def run(self, command, *, input=None, timeout=600):
        """Run one cmd.exe command; return (exit code, stdout bytes, stderr text)."""
        try:
            proc = subprocess.run([*self.ssh, command], input=input or b"", capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RunError(f"{self.target} did not answer within {timeout} s", exit=None,
                           command=command) from None
        return proc.returncode, proc.stdout, proc.stderr.decode(errors="replace")

    def cmd(self, command, *, input=None, timeout=600):
        rc, out, err = self.run(command, input=input, timeout=timeout)
        if rc != 0:
            raise RunError(f"Command failed on {self.target} (exit {rc})", exit=rc, stderr=err[-TAIL:],
                           command=command)
        return out

    def send(self, files, dest):
        self.cmd(f"(if not exist {dest} mkdir {dest}) && tar -xzf - -C {dest}", input=tar_bytes(files))

    def fetch(self, src, local):
        payload = self.cmd(f"tar -czf - -C {src} .")
        local = Path(local)
        local.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
            archive.extractall(local, filter="data")

    def remove(self, path):
        self.run(f"if exist {path} rmdir /s /q {path}", timeout=120)

    def exists(self, path):
        out = self.cmd(f"if exist {path} (echo present) else (echo missing)", timeout=60)
        return out.strip() == b"present"

    # Word

    def word_status(self):
        # word-win exits 1 when the worker is stopped or stale, still printing its state on stdout.
        rc, out, err = self.run(f"{self.word_win} status", timeout=60)
        if rc == 255:
            raise RunError(f"Cannot reach {self.target}", exit=rc, stderr=err[-TAIL:])
        try:
            status = json.loads(out)
        except json.JSONDecodeError:
            raise RunError(f"word-win status did not return JSON (exit {rc})", exit=rc,
                           stderr=(err or out.decode(errors="replace"))[-TAIL:]) from None
        if status.get("running") is False:
            raise RunError(f"The Word worker on {self.target} is not running. Its scheduled task starts it when "
                           "the operator logs on to the desktop.", status=status)
        if status.get("state") not in ("idle", "busy") or not status.get("fresh"):
            raise RunError(f"The Word worker is not ready (state {status.get('state')!r}, "
                           f"fresh {status.get('fresh')!r})", status=status)
        return status

    def word_render(self, docx, req, job, out):
        return self._job(job, docx, req, out, self.win_root, self.word_win)

    # Candidates

    def ensure_fonts(self, expected):
        target = self.base + r"\fonts" + "\\" + expected.removeprefix("sha256:")[:12]
        if self.exists(target + r"\fontset.ok"):
            return target
        tools = self.base + r"\tools"
        self.send({"remote_fonts.py": FONTS_SCRIPT.read_bytes()}, tools)
        self.cmd(f"{self.python} -B {tools}\\remote_fonts.py {target} {expected}", timeout=900)
        return target

    def ensure_impl(self, impl_dir, tree):
        impl_dir = Path(impl_dir).resolve()
        top = Path(git(impl_dir, "rev-parse", "--show-toplevel").strip())
        sub = impl_dir.relative_to(top).as_posix()
        target = self.base + r"\impl" + "\\" + f"{top.name}-{digest(tree.tree.encode())[:12]}"
        win_impl = target + "\\" + sub.replace("/", "\\")
        if self.exists(target + r"\.bench-ready"):
            return win_impl
        bundle = subprocess.run(["git", "bundle", "create", "-", "HEAD"], cwd=top, check=True,
                                capture_output=True, timeout=300).stdout
        overlay, deleted = {}, []
        if tree.dirty:
            changed = git(top, "diff", "HEAD", "--name-only", "--no-renames", "-z", "--", sub).split("\0")
            untracked = git(top, "ls-files", "-z", "-o", "--exclude-standard", "--", sub).split("\0")
            for name in filter(None, changed + untracked):
                if (top / name).is_file():
                    overlay[name] = (top / name).read_bytes()
                else:
                    deleted.append(name)
        stage = self.base + r"\stage" + "\\" + target.rsplit("\\", 1)[1]
        self.remove(target)
        self.remove(stage)
        self.send({"repo.bundle": bundle, "overlay.tar": tar_bytes(overlay, gzip=False)}, stage)
        try:
            self.cmd(" && ".join([
                f"git -c advice.detachedHead=false clone --quiet {stage}\\repo.bundle {target}",
                f"tar -xf {stage}\\overlay.tar -C {target}",
                *(f'del /f /q "{target}\\{name.replace("/", chr(92))}"' for name in deleted),
                f"cd /d {win_impl}",
                "set \"UV_OFFLINE=1\"",
                f"uv sync --locked --offline --quiet --project {win_impl}",
                f"echo ready> {target}\\.bench-ready",
            ]), timeout=900)
        except RunError:
            self.remove(target)
            raise
        finally:
            self.remove(stage)
        self.prune(top.name, keep=target.rsplit("\\", 1)[1])
        return win_impl

    def prune(self, repo, keep, newest=KEEP_TREES):
        """Remove all but the newest shipped trees of one repository from the host."""
        rc, out, _ = self.run(f"dir /b /ad /o-d {self.base}\\impl", timeout=60)
        if rc != 0:
            return
        names = [n.strip() for n in out.decode(errors="replace").splitlines()]
        mine = [n for n in names if n.startswith(repo + "-") and len(n) == len(repo) + 13]
        for name in [n for n in mine if n != keep][newest - 1:]:
            self.remove(self.base + r"\impl" + "\\" + name)

    def run_impl(self, win_impl, entry, docx, req, job, out):
        return self._job(job, docx, req, out, win_impl, " ".join(entry))

    # Shared job flow: send inputs, run, fetch outputs, always clean up.

    def _job(self, job, docx, req, out, cwd, program):
        jobdir = self.base + r"\jobs" + "\\" + job
        try:
            self.send({"doc.docx": docx, "request.json": json.dumps(req).encode()}, jobdir)
            rc, _, err = self.run(f'cd /d {cwd} && set "PYTHONUTF8=1" && set "UV_OFFLINE=1" && '
                                  f'set "DOCLOOP_SPEC={self.win_root}\\spec" && '
                                  f"{program} run --request {jobdir}\\request.json --out {jobdir}\\out",
                                  timeout=req.get("deadline_ms", 120000) // 1000 + 120)
            if rc == 255:
                raise RunError(f"Lost the connection to {self.target}", exit=rc, stderr=err[-TAIL:])
            try:
                self.fetch(jobdir + r"\out", out)
            except RunError:
                raise RunError(f"The implementation wrote no output (exit {rc})", exit=rc,
                               stderr=err[-TAIL:]) from None
            return check_response(req, Path(out), rc, err)
        finally:
            self.remove(jobdir)

    def entry(self, impl_dir):
        return list(manifest(impl_dir)["entry"]["run"])
