"""Run implementations through the protocol, from their working trees, uncommitted changes included."""

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from ratchet.protocol import canonical, contained, digest, read, validate, write

SCHEMAS = {  # interface -> (schema file, params def, result def, method)
    "renderer": ("render", "RenderParams", "RenderResult", "render"),
    "comparator": ("diff", "CompareParams", "CompareResult", "compare"),
}
TAIL = 4000


class RunError(RuntimeError):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details

    def describe(self):
        stderr = self.details.get("stderr")
        return f"{self}\n{stderr}" if stderr else str(self)


@dataclass(frozen=True)
class Tree:
    commit: str
    dirty: bool
    tree: str

    def as_dict(self):
        return asdict(self)


def git(directory, *args, text=True):
    return subprocess.run(["git", *args], cwd=directory, check=True, capture_output=True, text=text,
                          timeout=60).stdout


def tree_state(impl_dir):
    """The commit, plus a hash of uncommitted and untracked changes under impl_dir when there are any."""
    impl_dir = Path(impl_dir)
    commit = git(impl_dir, "rev-parse", "HEAD").strip()
    status = git(impl_dir, "status", "--porcelain", "--", ".").strip()
    if not status:
        return Tree(commit, False, commit)
    diff = git(impl_dir, "diff", "HEAD", "--binary", "--", ".", text=False)
    parts = [diff]
    untracked = git(impl_dir, "ls-files", "-z", "-o", "--exclude-standard", "--", ".").split("\0")
    for name in sorted(n for n in untracked if n):
        path = impl_dir / name
        if path.is_file():
            parts += [name.encode(), b"\0", path.read_bytes(), b"\0"]
    return Tree(commit, True, commit + "+" + digest(b"".join(parts))[:12])


def request(interface, method, params, deadline_ms=120000):
    schema, params_def, _, expected = SCHEMAS[interface]
    if method != expected:
        raise ValueError(f"{interface} has no method {method}")
    validate(schema, params_def, params)
    req = {"schema": "docloop.request/1", "id": digest(canonical(params).encode())[:32],
           "interface": interface, "method": method, "deadline_ms": deadline_ms, "params": params}
    validate("common", "Request", req)
    return req


def manifest(impl_dir):
    data = read(Path(impl_dir) / "docloop.impl.json")
    validate("impl", None, data)
    return data


def command(impl_dir):
    cmd = list(manifest(impl_dir)["entry"]["run"])
    first = cmd[0].replace("\\", "/")
    if "/" in first and not Path(first).is_absolute():
        # Relative to the implementation; absolute() keeps venv symlinks intact.
        cmd[0] = str((Path(impl_dir) / first).absolute())
    return cmd


def check_response(req, out, rc=None, stderr=""):
    """Read and validate out/response.json for req; raise RunError when missing, invalid or an error."""
    path = out / "response.json"
    if not path.is_file():
        raise RunError("The implementation wrote no response", exit=rc, stderr=stderr[-TAIL:])
    try:
        response = read(path)
        validate("common", "Response", response)
    except ValueError as exc:
        raise RunError(f"Invalid response: {exc}", exit=rc, stderr=stderr[-TAIL:]) from None
    if response["id"] != req["id"]:
        raise RunError("The response answers another request", exit=rc)
    if response["status"] == "error":
        error = response.get("error") or {}
        raise RunError(f'{error.get("code", "error")}: {error.get("message", "")}', exit=rc,
                       stderr=stderr[-TAIL:], error=error)
    schema, _, result_def, _ = SCHEMAS[req["interface"]]
    try:
        validate(schema, result_def, response.get("result"))
    except ValueError as exc:
        raise RunError(f"Invalid result: {exc}", exit=rc) from None
    return response


def artifact(out, ref):
    """The local path of an artifact named in a response, kept inside out."""
    return contained(Path(out), ref["path"])


def run_local(impl_dir, req, out, timeout=180):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    request_file = out.with_suffix(".json")
    write(request_file, req)
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)  # keep Bench's environment out of the implementation's uv project
    try:
        proc = subprocess.run([*command(impl_dir), "run", "--request", str(request_file.resolve()),
                               "--out", str(out.resolve())], cwd=impl_dir, env=env, capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RunError(f"Timed out after {timeout} s", stderr=(exc.stderr or "")[-TAIL:]) from None
    return check_response(req, out, proc.returncode, proc.stderr)


def dumps(value):
    return json.dumps(value, ensure_ascii=False)
