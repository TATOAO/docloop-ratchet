"""Carry a verified advisory baseline forward using an operator-supplied decision."""

import json
import subprocess
import sys
from datetime import datetime
from uuid import uuid4

from .iteration import measure
from .protocol import contained, invalid_float, read, require, sha256, validate, write


def validate_gate(gate, evidence):
    validate("loop", "Gate", gate)
    require(gate["policy"]["id"].startswith("advisory-") and gate["policy"]["version"].strip()
            and gate["decided_by"] == "policy", "expected a versioned advisory policy result")
    require(gate["reasons"] and all(s.strip() for s in gate["reasons"]), "empty decision reason")
    require(datetime.fromisoformat(gate["decided_at"]).tzinfo is not None, "missing decision time zone")
    for key in ("baseline", "candidate"):
        require(gate[key] == evidence[key]["id"], f"wrong {key} run ID in decision")
    rows = evidence["cases"]
    for item in gate.get("regressions", []):
        metric = item["metric"]
        require(any(r["case"] == item["case"] and r["before"].get(metric) == item["before"]
                    and r["after"].get(metric) == item["after"] for r in rows),
                "regression does not match a measured case")
    if gate["decision"] == "accept":
        require(evidence["fontset"] == evidence["reference_fontset"], "cannot advance with unmatched fontsets")


def decide(policy, data, expected_hash):
    """Only execute code supplied explicitly by the operator, never a path in a document."""
    require(sha256(policy) == expected_hash, "policy changed while measuring")
    result = subprocess.run([sys.executable, "-I", "-B", str(policy.resolve())],
                            input=json.dumps(data, allow_nan=False).encode(),
                            stdout=subprocess.PIPE, timeout=30, check=True)
    require(sha256(policy) == expected_hash, "policy changed while deciding")
    decision = json.loads(result.stdout, parse_constant=invalid_float)
    validate_gate(decision, data)
    return decision


def baseline(root, policy_hash):
    state = contained(root, "active.json")
    if not state.exists():
        return contained(root, "baseline/run.json"), None
    current = read(state)
    require(current["advisory"] is True and current["policy_sha256"] == policy_hash,
            "policy changed, use a new advisory workspace")
    path = contained(root, current["run"])
    require(sha256(path) == current["sha256"] and read(path)["id"] == current["id"],
            "active run changed")
    if path != contained(root, "baseline/run.json"):
        # A promoted run has an immutable decision and measurement alongside it.
        directory = path.parent
        gate_path = contained(directory, "gate.json")
        iteration = contained(directory, "iteration.json")
        require(directory.parent == root / "runs" and path.name == "run.json"
                and read(contained(directory, "selection.json")) == current
                and sha256(gate_path) == current["gate_sha256"]
                and sha256(iteration) == current["iteration_sha256"], "selection evidence changed")
        gate, data = read(gate_path), read(iteration)
        validate_gate(gate, data)
        require(gate["decision"] == "accept" and gate["policy"] == current["policy"]
                and gate["candidate"] == current["id"] and data["candidate"]["sha256"] == current["sha256"],
                "active run has no matching acceptance")
    return path, current


def cycle(args):
    """Only an explicit cycle can move the active pointer. The two runs remain immutable."""
    root = args.workspace.resolve(strict=True)
    lock = root / ".cycle.lock"
    lock.touch(exist_ok=False)
    try:
        policy_hash = sha256(args.policy)
        args.baseline, old_state = baseline(root, policy_hash)
        args.corpus = contained(root, "data/corpus.json")
        args.references = contained(root, "capture")
        args.out = contained(root, "runs/" + uuid4().hex)
        args.out.mkdir(parents=True)
        print(f"Writing to {args.out}")
        status, data = measure(args)
        if status:
            return status
        gate = decide(args.policy, data, policy_hash)
        require(old_state is None or gate["policy"] == old_state["policy"], "policy identity changed")
        trial = args.out / "run.json"
        iteration = args.out / "iteration.json"
        require(sha256(args.baseline) == data["baseline"]["sha256"] and
                sha256(trial) == data["candidate"]["sha256"] and read(iteration) == data,
                "evidence changed during decision")
        require(baseline(root, policy_hash) == (args.baseline, old_state), "baseline changed during decision")
        accepted = gate["decision"] == "accept"
        selected = data["candidate" if accepted else "baseline"]
        path = trial if accepted else args.baseline
        state = dict(advisory=True, run=path.relative_to(root).as_posix(), id=selected["id"],
                     sha256=selected["sha256"], policy=gate["policy"], policy_sha256=policy_hash)
        write(args.out / "gate.json", gate)
        if accepted:
            state.update(gate_sha256=sha256(args.out / "gate.json"), iteration_sha256=sha256(iteration))
        elif old_state:
            state = old_state
        write(args.out / "selection.json", state)
        pending = args.out / ".active.tmp"
        write(pending, state)
        print(f'Advisory decision {gate["decision"]}. Selecting baseline {selected["id"]}.', flush=True)
        pending.replace(root / "active.json")
        return 0 if accepted else 3
    finally:
        lock.unlink()
