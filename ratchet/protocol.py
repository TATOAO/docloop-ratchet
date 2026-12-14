"""File and batch protocol checks shared by reference capture and advisory runs."""

import hashlib
import json
import os
import subprocess
from pathlib import Path, PureWindowsPath

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

BASE = "https://docloop.invalid/schemas/"
SPEC = Path(os.environ.get("DOCLOOP_SPEC", Path(__file__).resolve().parents[2] / "docloop-spec"))
TIMEOUT = 120


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_float)


def invalid_float(value):
    raise ValueError(f"invalid JSON number {value}")


def write(path, value):
    path.write_bytes((json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


SCHEMAS = Registry().with_resources(
    (BASE + p.name, Resource.from_contents(read(p))) for p in (SPEC / "schemas").glob("*.json")
)


def validate(schema, name, obj):
    require((SPEC / "schemas" / f"{schema}.schema.json").is_file(),
            "missing DocLoop schemas, set DOCLOOP_SPEC to a spec checkout")
    ref = BASE + schema + ".schema.json" + (f"#/$defs/{name}" if name else "")
    validator = Draft202012Validator({"$ref": ref}, registry=SCHEMAS)
    error = next(validator.iter_errors(obj), None)
    if error:
        raise ValueError(f"{name or schema} {error.json_path} failed {error.validator} validation")


def contained(root, relative):
    require(isinstance(relative, str) and not PureWindowsPath(relative).anchor, "expected a relative artifact path")
    path = (root / relative.replace("\\", "/")).resolve()
    require(path.is_relative_to(root.resolve()), "path escapes artifact directory")
    return path


def artifact(root, ref):
    path = contained(root, ref["path"])
    require(sha256(path) == ref.get("sha256"), f"missing or incorrect artifact hash in {root}")
    return path


def fontset(directory):
    files = {}
    for path in directory.iterdir():
        if path.suffix.lower() in {".ttf", ".ttc", ".otf", ".otc"}:
            require(path.is_file() and not path.is_symlink(), "expected regular font files")
            files[path.name] = sha256(path)
    require(files, "empty fontset")
    identifier = "sha256:" + digest("\n".join(sorted(files.values())).encode())
    manifest = directory / "fontset.json"
    if manifest.exists():
        declared = read(manifest)
        validate("common", "Fontset", declared)
        require(declared["id"] == identifier and len(files) == len(declared["files"])
                and files == {f["file"]: f["sha256"] for f in declared["files"]}, "fontset manifest mismatch")
    return identifier


class Implementation:
    """Run only operator-selected, trusted checkouts, never code from an input bundle."""

    def __init__(self, root, interface, role):
        self.root = root.resolve()
        self.interface = interface
        manifest = read(self.root / "docloop.impl.json")
        validate("impl", None, manifest)
        require(manifest["implements"].get(interface) == "1" and manifest["role"] == role,
                f"expected a {role} implementing {interface}/1")
        require(manifest["determinism"]["deterministic"], "only deterministic implementations supported")
        self.command = list(manifest["entry"]["run"])
        self.env = os.environ.copy()
        self.env.pop("VIRTUAL_ENV", None)  # Keep the runner's uv environment out of child projects.
        if "/" in self.command[0] or "\\" in self.command[0]:
            self.command[0] = str((self.root / self.command[0].replace("\\", "/")).resolve())
        described = subprocess.check_output([*self.command, "describe"], cwd=self.root, env=self.env, timeout=TIMEOUT)
        require(json.loads(described) == manifest, "describe disagrees with the manifest")
        self.version = manifest["version"]
        self.identity = {"impl": manifest["id"], "commit": self.git("rev-parse", "HEAD")}
        require(not self.git("status", "--porcelain", "--", "."), f"uncommitted changes in {root}")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, timeout=30).decode().strip()

    def call(self, directory, params):
        renderer = self.interface == "renderer"
        schema, method = ("render", "render") if renderer else ("diff", "compare")
        req = dict(schema="docloop.request/1", id=digest(canonical(params).encode()),
                   interface=self.interface, method=method, params=params, deadline_ms=TIMEOUT * 1000)
        validate("common", "Request", req)
        validate(schema, method.title() + "Params", params)
        request = directory.with_suffix(".json")
        directory.mkdir(parents=True)
        write(request, req)
        rc = subprocess.run([*self.command, "run", "--request", str(request.resolve()), "--out",
                             str(directory.resolve())], cwd=self.root, env=self.env, timeout=TIMEOUT + 10).returncode
        response = read(contained(directory, "response.json"))
        validate("common", "Response", response)
        require(response["id"] == req["id"], "wrong response ID")
        if response["status"] == "error":
            require(rc in (1, 2, 3, 4), "exit code disagrees with error response")
            raise BatchError(response["error"])
        require(rc == 0 and response.get("error") is None, "exit code disagrees with response")
        prov = response["provenance"]
        require(not prov.get(f"x-{self.identity['impl']}.dirty") and prov["interface"] == self.interface + "/1"
                and prov["version"] == self.version
                and all(prov.get(k) == v for k, v in self.identity.items()), "implementation provenance mismatch")
        validate(schema, method.title() + "Result", response.get("result"))
        return response


class BatchError(Exception):
    def __init__(self, error):
        super().__init__(error["code"] + " - " + error["message"])
        self.error = error
