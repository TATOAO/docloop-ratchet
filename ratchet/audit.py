"""Rebuild public advisory measurements from their artifacts before comparing them."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from .protocol import Implementation, artifact, canonical, contained, digest, read, require, sha256, validate
from .reference import load_jobs, load_references
from .run import MEASUREMENT, score, summarize


def without_paths(params, renderer):
    """Compare content identities after a move. Never open paths in old request logs."""
    obj = deepcopy(params)
    files = (obj["document"], obj["fontset"]) if renderer else (obj["left"]["pdf"], obj["right"]["pdf"])
    for file in files:
        file.pop("path")
    return obj


class SavedBatch:
    """Replay one side of score() from files under a trusted run directory."""

    def __init__(self, identity, renderer, recheck=None):
        self.identity = identity
        self.renderer = renderer
        self.recheck = recheck
        self.platform = None
        self.version = None
        self.outputs = []

    def call(self, directory, params):
        method, interface, schema = ("render", "renderer", "render") if self.renderer else (
            "compare", "comparator", "diff")
        req = read(contained(directory.parent, directory.name + ".json"))
        validate("common", "Request", req)
        validate(schema, method.title() + "Params", req["params"])
        require((req["method"], req["interface"]) == (method, interface), "wrong saved method")
        require(req["id"] == digest(canonical(req["params"]).encode()), "saved request ID mismatch")
        require(without_paths(req["params"], self.renderer) == without_paths(params, self.renderer),
                f"saved {method} parameters differ")
        response = read(contained(directory, "response.json"))
        validate("common", "Response", response)
        require(response["id"] == req["id"] and response["status"] != "error" and not response.get("error"),
                "invalid saved response")
        validate(schema, method.title() + "Result", response.get("result"))
        prov = response["provenance"]
        require(prov["interface"] == interface + "/1" and not prov.get(f"x-{prov['impl']}.dirty")
                and all(prov.get(k) == v for k, v in self.identity.items()), f"wrong saved {interface} identity")
        platform = prov["host"]["platform"]
        validate("common", "Platform", platform)
        if self.platform is None:
            self.platform, self.version = platform, prov["version"]
        require((self.platform, self.version) == (platform, prov["version"]), "mixed platforms or versions")
        result = response["result"]["pdf" if self.renderer else "report"]
        self.outputs.append((result["sha256"], response["status"], response.get("warnings", [])))
        if not self.renderer:
            for side in ("left", "right"):
                require(prov["inputs"][side] == "sha256:" + params[side]["pdf"]["sha256"],
                        f"wrong saved {side} comparison input")
            if self.recheck:
                with TemporaryDirectory() as tmp:
                    out = Path(tmp) / "rescore"
                    repeated = self.recheck.call(out, params)
                    actual = artifact(out, repeated["result"]["report"])
                    require(sha256(actual) == response["result"]["report"]["sha256"]
                            and repeated["status"] == response["status"]
                            and repeated.get("warnings", []) == response.get("warnings", [])
                            and repeated["provenance"]["host"]["platform"] == platform
                            and repeated["provenance"]["version"] == self.version,
                            "saved comparison did not reproduce")
        return response


def audit(path, corpus_path, snapshot, *, rescore=None):
    """Check one complete run. Optionally remeasure its PDFs with a frozen comparator."""
    run = read(path)
    validate("loop", "Run", run)
    summary = run["summary"]
    require(summary.get("advisory") is True and run["kind"] == "render" and len(run["judges"]) == 1,
            "expected an advisory single-comparator render run")
    corpus, jobs = load_jobs(corpus_path)
    require(run["corpus"] == corpus and len(run["cases"]) == len(jobs), "wrong run coverage")
    refs = load_references(snapshot, corpus, jobs)
    require(run["reference"] == refs[0].identity and summary["reference_index_sha256"] ==
            sha256(snapshot / "index.json") and summary["reference_fontset"] == refs[0].fontset,
            "wrong run reference")
    require(summary["fontsets_match"] is (run["fontset"] == refs[0].fontset)
            and summary["measurement"] == MEASUREMENT, "wrong measurement settings")
    judge = run["judges"][0]
    comparator = Implementation(rescore, "comparator", "candidate") if rescore else None
    if comparator:
        require(comparator.identity == judge, "wrong comparator for remeasurement")
    subject = SavedBatch(run["subject"], True)
    comparison = SavedBatch(judge, False, comparator)
    for i, (row, job, ref) in enumerate(zip(run["cases"], jobs, refs, strict=True)):
        expected = {"case": job.case["id"], "split": job.case["split"], "view": job.view,
                    "artifacts": f"cases/{i:04d}"}
        require(row["status"] != "error" and row.get("artifacts") == expected["artifacts"],
                "missing measurement or wrong artifact directory")
        for part in ("subject", "comparison"):
            directory = path.parent / expected["artifacts"] / part
            require(directory.resolve() == path.parent.resolve() / expected["artifacts"] / part,
                    "redirected artifact directory")
        score(path.parent, expected, job, ref, {"id": run["fontset"], "path": ""}, subject, comparison)
        require(row == expected, f"saved case {i} disagrees with the original artifacts")
    recomputed = {**run, "summary": {}}
    summarize(recomputed, None)
    for key in ("counts", "first_divergences", "train", "regression"):
        require(summary.get(key) == recomputed["summary"].get(key), f"inconsistent {key} summary")
    environment = {"renderer": subject.platform, "comparator": comparison.platform,
                   "comparator_version": comparison.version}
    return run, environment, (subject.version, subject.outputs, comparison.outputs)
