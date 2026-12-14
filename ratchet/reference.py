"""Capture and verify a portable snapshot of public reference bundles (06 §4)."""

import re
from dataclasses import dataclass
from pathlib import Path

from .protocol import Implementation, artifact, canonical, contained, digest, read, require, sha256, validate, write


@dataclass(frozen=True)
class Job:
    case: dict
    view: dict
    document: Path

    def params(self):
        return {"document": {"path": str(self.document), "sha256": self.case["sha256"]},
                "outputs": ["pdf"], "view": self.view}


@dataclass(frozen=True)
class Reference:
    identity: dict
    fontset: str
    side: dict
    warnings: list
    page_count: int


def load_jobs(path):
    corpus = read(path)
    validate("loop", "Corpus", corpus)
    cases = corpus["cases"]
    require(cases and all(c["split"] in ("train", "regression") and c["redistributable"] for c in cases),
            "expected a nonempty public train/regression manifest")
    require(len({c["id"] for c in cases}) == len(cases), "duplicate case ID")
    jobs = []
    for case in cases:
        doc = contained(path.parent, f'corpus/{case["sha256"]}.docx')
        require(sha256(doc) == case["sha256"], "document hash mismatch")
        seen = set()
        for raw in case.get("views", [{"revisions": "final"}]):
            view = {"comments": False, **raw}
            if view["revisions"] != "markup":
                view["comments"] = False
            require(canonical(view) not in seen, "duplicate case view")
            seen.add(canonical(view))
            jobs.append(Job(case, view, doc))
    return {"id": corpus["id"], "sha256": sha256(path)}, jobs


def bundle(directory, response, job):
    result = response["result"]
    validate("render", "RenderResult", result)
    prov = response["provenance"]
    require(prov["interface"] == "renderer/1" and prov.get("inputs", {}).get("document")
            == "sha256:" + job.case["sha256"], "wrong renderer input")
    require({"comments": False, **result["view"]} == job.view, "wrong render view")
    pdf = result["pdf"]
    path = artifact(directory, pdf)
    return {"kind": "render_bundle", "pdf": {"path": str(path), "sha256": pdf["sha256"]}, "view": job.view}


def reference_details(response, job):
    validate("common", "Response", response)
    require(response["status"] == "ok" and not response.get("error"), "incomplete reference")
    prov = response["provenance"]
    host = prov["host"]
    require(not prov.get(f"x-{prov['impl']}.dirty") and prov["commit"] and host["export_settings"]
            and host["reference_build"], "incomplete reference provenance")
    identity = {"impl": prov["impl"], "commit": prov["commit"], "build": host["reference_build"]}
    # Serialize structured fields canonically and delimit the six fields from 06 §4.
    settings_hash = digest(canonical(host["export_settings"]).encode())
    fields = [job.case["sha256"], prov["impl"], identity["build"], settings_hash,
              prov["fontset"], canonical(job.view)]
    key = digest("|".join(fields).encode())
    build = re.sub(r"[^a-z0-9.]+", "-", identity["build"].lower().removeprefix("microsoft ")).strip(".-")
    require(build, "invalid build")
    return identity, f"refs/{build}/{key}"


def capture(args):
    corpus, jobs = load_jobs(args.corpus)
    renderer = Implementation(args.renderer, "renderer", "reference")
    entries = []
    captured = {}
    for i, job in enumerate(jobs):
        key = job.case["sha256"], canonical(job.view)
        if key in captured:
            entries.append(captured[key])
            continue
        stage = args.out / "requests" / str(i)
        response = renderer.call(stage, job.params())
        bundle(stage, response, job)
        _, relative = reference_details(response, job)
        target = args.out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise ValueError("duplicate reference key")
        stage.rename(target)
        entries.append({"path": relative, "sha256": sha256(target / "response.json")})
        captured[key] = entries[-1]
    write(args.out / "index.json", {"corpus": corpus, "entries": entries})
    print(f"Captured {len(entries)} reference bundles in {args.out}")


def load_references(root, corpus, jobs):
    index = read(contained(root, "index.json"))
    require(index["corpus"] == corpus and len(index["entries"]) == len(jobs), "wrong reference corpus")
    refs = []
    for job, entry in zip(jobs, index["entries"], strict=True):
        directory = contained(root, entry["path"])
        path = contained(directory, "response.json")
        require(sha256(path) == entry["sha256"], "reference response hash mismatch")
        response = read(path)
        identity, relative = reference_details(response, job)
        require(entry["path"] == relative, "wrong reference cache key")
        side = bundle(directory, response, job)
        refs.append(Reference(identity, response["provenance"]["fontset"], side, response.get("warnings", []),
                              response["result"]["page_count"]))
    require(all(r.identity == refs[0].identity and r.fontset == refs[0].fontset for r in refs),
            "mixed reference sources or fontsets")
    return refs
