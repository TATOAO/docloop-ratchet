"""Core actions: render a version, compare two renders, and run them as background jobs.

Every action takes the caller ("operator" or "agent") and returns JSON-compatible values, so the HTTP
server and a later MCP server can both wrap it unchanged.
"""

import json
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ratchet.protocol import canonical, digest, fontset, sha256

from . import pages
from .runner import RunError, artifact, request, run_local, tree_state
from .store import now, read_json, write_json

VIEW = {"revisions": "final", "comments": False}
RENDERERS = {
    "word": {"label": "Word", "host": "remote", "role": "reference"},
    "press": {"label": "Press · Word fonts", "host": "remote", "role": "candidate"},
    "press-local": {"label": "Press · local preview", "host": "local", "role": "candidate",
                    "note": "fontset differs from Word"},
}
COMPARISONS = {("word", "press"), ("word", "press-local")}
STEPS = [f"render:{r}" for r in RENDERERS] + [f"compare:{a}:{b}" for a, b in sorted(COMPARISONS)]
LOUPE_PARAMS = {"dpi": 144, "metrics": ["page_count_delta", "pixel_diff_ratio", "visual_region_count"],
                "outputs": ["report.json"], "options": {"x-loupe-pixel.threshold": 0}}


def key16(value):
    return digest(canonical(value).encode())[:16]


class Bench:
    def __init__(self, store, remote, impls, preview_fonts, workers=4):
        self.store = store
        self.remote = remote
        self.impls = {k: Path(v) for k, v in impls.items()}
        self.preview_fonts = Path(preview_fonts)
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="bench-job")
        self.host_locks = {"remote": threading.Lock(), "local": threading.Lock()}
        self.cache_locks = {}
        self.lock = threading.Lock()
        self.jobs_by_id = {}

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    # Read-only views

    def renderers(self):
        return [{"id": k, **v} for k, v in RENDERERS.items()]

    def latest_render(self, doc_id, vid, renderer, caller):
        self.store.document(doc_id, caller)
        path = self._render_root(doc_id, vid, renderer) / "latest.json"
        return read_json(self.store.doc_path(doc_id) / read_json(path)["path"]) if path.is_file() else None

    def latest_compare(self, doc_id, vid, left, right, caller):
        """The newest comparison, with current=False when either side has been rendered again since."""
        self.store.document(doc_id, caller)
        path = self.store.doc_path(doc_id) / "compares" / "latest" / f"{vid}-{left}-{right}.json"
        if not path.is_file():
            return None
        record = read_json(self.store.doc_path(doc_id) / read_json(path)["path"])
        sides = [self.latest_render(doc_id, vid, r, caller) for r in (left, right)]
        def matches(side, name):  # records written before PDF hashes were stored fall back to render keys
            if side is None:
                return False
            if f"{name}_pdf" in record:
                return side["pdf_sha256"] == record[f"{name}_pdf"]
            return side["key"] == record.get(f"{name}_render")
        record["current"] = all(matches(side, name) for side, name in zip(sides, ("left", "right")))
        return record

    def job(self, job_id, caller):
        with self.lock:
            job = self.jobs_by_id.get(job_id)
            if job is None:
                raise KeyError(job_id)
            snapshot = json.loads(json.dumps(job))
        self.store.document(snapshot["doc"], caller)
        return snapshot

    def jobs(self, doc_id, caller):
        self.store.document(doc_id, caller)
        with self.lock:
            found = [json.loads(json.dumps(j)) for j in self.jobs_by_id.values() if j["doc"] == doc_id]
        return sorted(found, key=lambda j: j["created"], reverse=True)

    # Jobs

    def submit(self, doc_id, vid, steps, caller, force=False):
        """Queue steps for a version; force renders again even when a cached render exists."""
        self.store.document(doc_id, caller)
        self.store.version_path(doc_id, vid)
        if not steps or any(step not in STEPS for step in steps):
            raise ValueError(f"steps must be a nonempty list from {STEPS}")
        job = {"id": uuid.uuid4().hex[:12], "doc": doc_id, "version": vid, "caller": caller, "status": "queued",
               "force": bool(force),
               "created": now(), "finished": None, "error": None,
               "steps": [{"name": s, "status": "queued", "error": None, "seconds": None} for s in steps]}
        with self.lock:
            self.jobs_by_id[job["id"]] = job
        self.store.log(doc_id, {"event": "job", "job": job["id"], "version": vid, "steps": steps, "caller": caller})
        self.pool.submit(self._run_job, job)
        return job["id"]

    def _set(self, job, **changes):
        with self.lock:
            job.update(changes)

    def _set_step(self, step, **changes):
        with self.lock:
            step.update(changes)

    def _run_job(self, job):
        self._set(job, status="running")
        for i, step in enumerate(job["steps"]):
            self._set_step(step, status="running")
            started = time.monotonic()
            try:
                kind, *args = step["name"].split(":")
                if kind == "render":
                    cached = self._render(job, args[0])
                else:
                    cached = self._compare(job, *args)
                self._set_step(step, status="cached" if cached else "done",
                               seconds=round(time.monotonic() - started, 1))
            except Exception as exc:  # report every failure on the page instead of losing it in a thread
                message = exc.describe() if isinstance(exc, RunError) else f"{type(exc).__name__}: {exc}"
                if not isinstance(exc, (RunError, ValueError)):
                    message += "\n" + traceback.format_exc(limit=5)
                self._set_step(step, status="error", error=message, seconds=round(time.monotonic() - started, 1))
                for rest in job["steps"][i + 1:]:
                    self._set_step(rest, status="skipped")
                self._set(job, status="error", error=f"{step['name']}: {message}", finished=now())
                self.store.log(job["doc"], {"event": "job_error", "job": job["id"], "step": step["name"],
                                            "error": message[-2000:]})
                return
        self._set(job, status="done", finished=now())
        self.store.log(job["doc"], {"event": "job_done", "job": job["id"]})

    # Rendering

    def _render_root(self, doc_id, vid, renderer):
        sha = read_json(self.store.version_path(doc_id, vid) / "version.json")["sha256"]
        return self.store.doc_path(doc_id) / "renders" / sha / renderer

    def _cache_lock(self, key):
        with self.lock:
            return self.cache_locks.setdefault(key, threading.Lock())

    def _render(self, job, renderer):
        if renderer not in RENDERERS:
            raise ValueError(f"unknown renderer {renderer}")
        doc_id, vid = job["doc"], job["version"]
        vdir = self.store.version_path(doc_id, vid)
        sha = read_json(vdir / "version.json")["sha256"]
        docx = (vdir / "doc.docx").read_bytes()
        host = RENDERERS[renderer]["host"]
        with self.host_locks[host]:
            plan = self._render_plan(renderer)
            root = self._render_root(doc_id, vid, renderer)
            target = root / key16(plan["key"])
            with self._cache_lock(str(target)):
                if (target / "render.json").is_file() and not job.get("force"):
                    self._point_latest(root, target)
                    return True
                record = self._render_now(job, renderer, plan, docx, sha, target)
            self._point_latest(root, target)
            self.store.log(doc_id, {"event": "render", "job": job["id"], "renderer": renderer,
                                    "status": record["status"], "key": record["key"]})
        return False

    def _render_plan(self, renderer):
        if renderer == "word":
            status = self.remote.word_status()
            return {"key": {"renderer": "word", "build": status["word_build"], "fontset": status["fontset"]},
                    "status": status}
        tree = tree_state(self.impls["press"])
        if renderer == "press":
            status = self.remote.word_status()
            return {"key": {"renderer": renderer, "tree": tree.tree, "fontset": status["fontset"]},
                    "tree": tree, "fontset": status["fontset"]}
        fonts = fontset(self.preview_fonts)
        return {"key": {"renderer": renderer, "tree": tree.tree, "fontset": fonts}, "tree": tree, "fontset": fonts}

    def _render_now(self, job, renderer, plan, docx, sha, target):
        staging = target.with_name(target.name + ".tmp")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        out = staging / "out"
        name = f"{job['id']}-{renderer}"
        document = {"path": "doc.docx", "sha256": sha}
        started = time.monotonic()
        try:
            if renderer == "word":
                req = request("renderer", "render", {"document": document, "outputs": ["pdf"], "view": VIEW})
                response = self.remote.word_render(docx, req, name, out)
            elif renderer == "press":
                fonts = self.remote.ensure_fonts(plan["fontset"])
                win_impl = self.remote.ensure_impl(self.impls["press"], plan["tree"])
                req = request("renderer", "render", {"document": document, "outputs": ["pdf"], "view": VIEW,
                                                     "fontset": {"path": fonts, "id": plan["fontset"]}})
                response = self.remote.run_impl(win_impl, self.remote.entry(self.impls["press"]), docx, req, name,
                                                out)
            else:
                local_doc = staging / "doc.docx"
                local_doc.write_bytes(docx)
                req = request("renderer", "render", {
                    "document": {"path": str(local_doc.resolve()), "sha256": sha}, "outputs": ["pdf"], "view": VIEW,
                    "fontset": {"path": str(self.preview_fonts.resolve()), "id": plan["fontset"]}})
                response = run_local(self.impls["press"], req, out)
            pdf_ref = response["result"]["pdf"]
            pdf = artifact(out, pdf_ref)
            if sha256(pdf) != pdf_ref["sha256"]:
                raise RunError("The PDF does not match the hash in the response")
            page_list = pages.rasterise(pdf, staging / "pages")
            rel = target.relative_to(self.store.doc_path(job["doc"])).as_posix()
            prov = response["provenance"]
            record = {
                "renderer": renderer, "label": RENDERERS[renderer]["label"], "role": RENDERERS[renderer]["role"],
                "note": RENDERERS[renderer].get("note"), "key": plan["key"], "status": response["status"],
                "warnings": response.get("warnings", []), "page_count": response["result"]["page_count"],
                "pdf": f"{rel}/out/{pdf.relative_to(out).as_posix()}", "pdf_sha256": pdf_ref["sha256"],
                "pages": [{**p, "png": f"{rel}/pages/{p['png']}"} for p in page_list],
                "provenance": prov, "tree": plan["tree"].as_dict() if "tree" in plan else None,
                "dirty": bool(plan["tree"].dirty) if "tree" in plan else bool(prov.get(f"x-{prov['impl']}.dirty")),
                "created": now(), "seconds": round(time.monotonic() - started, 1), "version": job["version"],
            }
            write_json(staging / "render.json", record)
            shutil.rmtree(target, ignore_errors=True)
            staging.rename(target)
            return record
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _point_latest(self, root, target):
        doc_dir = root.parents[2]
        write_json(root / "latest.json", {"path": (target / "render.json").relative_to(doc_dir).as_posix()})

    # Comparison

    def _compare(self, job, left, right):
        if (left, right) not in COMPARISONS:
            raise ValueError(f"cannot compare {left} with {right}")
        doc_id, vid = job["doc"], job["version"]
        doc_dir = self.store.doc_path(doc_id)
        sides = [self.latest_render(doc_id, vid, r, job["caller"]) for r in (left, right)]
        for name, side in zip((left, right), sides):
            if side is None:
                raise ValueError(f"render {name} first")
        tree = tree_state(self.impls["loupe"])
        key = key16({"left": sides[0]["pdf_sha256"], "right": sides[1]["pdf_sha256"], "loupe": tree.tree,
                     "params": LOUPE_PARAMS})
        target = doc_dir / "compares" / key
        latest = doc_dir / "compares" / "latest" / f"{vid}-{left}-{right}.json"
        with self.host_locks["local"], self._cache_lock(str(target)):
            cached = (target / "compare.json").is_file()
            if not cached:
                staging = target.with_name(key + ".tmp")
                shutil.rmtree(staging, ignore_errors=True)
                staging.mkdir(parents=True)
                try:
                    bundles = [{"kind": "render_bundle", "view": VIEW,
                                "pdf": {"path": str((doc_dir / s["pdf"]).resolve()), "sha256": s["pdf_sha256"]}}
                               for s in sides]
                    req = request("comparator", "compare", {"mode": "render", "left": bundles[0],
                                                            "right": bundles[1], **LOUPE_PARAMS})
                    response = run_local(self.impls["loupe"], req, staging / "out")
                    report = read_json(artifact(staging / "out", response["result"]["report"]))
                    rel = target.relative_to(doc_dir).as_posix()
                    record = {"key": key, "left": left, "right": right, "version": vid,
                              "left_render": sides[0]["key"], "right_render": sides[1]["key"],
                              "left_pdf": sides[0]["pdf_sha256"], "right_pdf": sides[1]["pdf_sha256"],
                              "metrics": report.get("metrics", {}), "diffs": report.get("diffs", []),
                              "first_divergence": report.get("first_divergence"),
                              "report": f"{rel}/out/{response['result']['report']['path']}",
                              "pairs": pages.pair(sides[0]["pages"], sides[1]["pages"]),
                              "tree": tree.as_dict(), "provenance": response["provenance"], "created": now()}
                    write_json(staging / "compare.json", record)
                    shutil.rmtree(target, ignore_errors=True)
                    staging.rename(target)
                finally:
                    shutil.rmtree(staging, ignore_errors=True)
            latest.parent.mkdir(parents=True, exist_ok=True)
            write_json(latest, {"path": (target / "compare.json").relative_to(doc_dir).as_posix()})
        self.store.log(doc_id, {"event": "compare", "job": job["id"], "left": left, "right": right, "key": key})
        return cached
