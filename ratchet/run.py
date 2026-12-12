"""Compare a candidate with frozen public renders and retain advisory evidence."""

import statistics
import uuid
from collections import Counter
from datetime import datetime, timezone

from .protocol import BatchError, Implementation, artifact, fontset, read, require, sha256, validate, write
from .reference import bundle, load_jobs, load_references

MEASUREMENT = {"mode": "render", "dpi": 144, "outputs": ["report.json"],
               "metrics": ["page_count_delta", "pixel_diff_ratio", "visual_region_count"]}


def check_metrics(metrics):
    require(set(metrics) == set(MEASUREMENT["metrics"]), "incomplete measurement")
    require(0 <= metrics["pixel_diff_ratio"] <= 1, "invalid pixel difference ratio")
    require(type(metrics["page_count_delta"]) is int, "invalid page count delta")
    require(type(metrics["visual_region_count"]) is int and metrics["visual_region_count"] >= 0,
            "invalid visual region count")


def check_report(report, left, right, left_pages, right_pages):
    validate("diff", "Report", report)
    require(report["mode"] == "render" and report.get("view", left["view"]) == left["view"],
            "wrong comparison mode or view")
    for key, side, pages in (("left", left, left_pages), ("right", right, right_pages)):
        require(report[key]["sha256"] == side["pdf"]["sha256"], "wrong PDF in comparison report")
        require(report[key].get("page_count", pages) == pages, f"{key} page count mismatch")
    metrics = {key: report["metrics"][key]["value"] for key in MEASUREMENT["metrics"]}
    check_metrics(metrics)
    require(metrics["page_count_delta"] == right_pages - left_pages, "inconsistent page count delta")
    require(metrics["visual_region_count"] == sum(d["kind"] == "visual.region" for d in report["diffs"]),
            "inconsistent visual region count")
    diffs = {diff["id"]: diff for diff in report["diffs"]}
    require(len(diffs) == len(report["diffs"]), "duplicate diff ID")
    first = report.get("first_divergence")
    if not diffs:
        require(first is None, "unexpected first divergence")
        return metrics, None
    require(first in diffs, "unresolved first divergence")
    diff = diffs[first]
    divergence = {"kind": diff["kind"], "features": diff.get("features", [])}
    for key in ("left", "right"):
        if (diff.get(key) or {}).get("anchor"):
            divergence["anchor"] = diff[key]["anchor"]
            break
    return metrics, divergence


def score(out, row, job, ref, fonts, subject, comparator):
    directory = out / row["artifacts"]
    row["warnings"] = list(ref.warnings)
    rendered = subject.call(directory / "subject", {**job.params(), "fontset": fonts})
    require(rendered["provenance"].get("fontset") == fonts["id"], "wrong candidate fontset")
    row["warnings"].extend(rendered.get("warnings", []))
    right = bundle(directory / "subject", rendered, job)
    left = ref.side
    compared = comparator.call(directory / "comparison", {**MEASUREMENT, "left": left, "right": right})
    row["warnings"].extend(compared.get("warnings", []))
    report = read(artifact(directory / "comparison", compared["result"]["report"]))
    metrics, divergence = check_report(report, left, right, ref.page_count, rendered["result"]["page_count"])
    row["metrics"] = {comparator.identity["impl"]: metrics}
    row["first_divergence"] = divergence
    row["status"] = "partial" if "partial" in (rendered["status"], compared["status"]) else "ok"


def check_baseline(previous, current):
    validate("loop", "Run", previous)
    for field in ("kind", "corpus", "reference", "judges", "fontset"):
        require(previous[field] == current[field], f"baseline {field} differs")
    for field in ("advisory", "measurement", "reference_index_sha256", "reference_fontset"):
        require(previous["summary"].get(field) == current["summary"][field], f"baseline {field} differs")
    require(previous["subject"]["impl"] == current["subject"]["impl"], "baseline subject differs")
    require(len(previous["cases"]) == len(current["cases"]), "baseline coverage differs")
    judge = current["judges"][0]["impl"]
    for old, new in zip(previous["cases"], current["cases"], strict=True):
        require(all(old.get(k) == new[k] for k in ("case", "split", "view")), "baseline cases differ")
        require(old["status"] != "error", "incomplete baseline")
        check_metrics(old.get("metrics", {}).get(judge, {}))


def summarize(record, previous):
    rows, summary = record["cases"], record["summary"]
    judge = record["judges"][0]["impl"]
    summary["counts"] = dict(Counter(row["status"] for row in rows))
    summary["first_divergences"] = dict(Counter(row["first_divergence"]["kind"] for row in rows
                                                if row.get("first_divergence")))
    if "error" in summary["counts"]:
        return  # Never report a mean or delta over a silently reduced sample.
    for split in ("train", "regression"):
        values = [r["metrics"][judge] for r in rows if r["split"] == split]
        if values:
            summary[split] = {metric: statistics.fmean(r[metric] for r in values)
                              for metric in MEASUREMENT["metrics"]}
    if previous:
        summary["baseline"] = previous["id"]
        changes = []
        for old, row in zip(previous["cases"], rows, strict=True):
            delta = {k: value - old["metrics"][judge][k] for k, value in row["metrics"][judge].items()}
            changes.append({"case": row["case"], "view": row["view"], "before": old["status"],
                            "after": row["status"], "delta": delta})
        summary["changes"] = changes


def evaluate(args, *, previous=None):
    """Measure the current checkout. The CLI verifies saved inputs in iteration.run()."""
    corpus, jobs = load_jobs(args.corpus)
    refs = load_references(args.references, corpus, jobs)
    subject = Implementation(args.subject, "renderer", "candidate")
    comparator = Implementation(args.comparator, "comparator", "candidate")
    fonts = {"path": str(args.fonts.resolve()), "id": fontset(args.fonts)}
    summary = {"advisory": True, "measurement": MEASUREMENT,
               "reference_index_sha256": sha256(args.references / "index.json"),
               "reference_fontset": refs[0].fontset, "fontsets_match": refs[0].fontset == fonts["id"]}
    rows = [{"case": job.case["id"], "split": job.case["split"], "view": job.view,
             "artifacts": f"cases/{i:04d}"} for i, job in enumerate(jobs)]
    run_id = datetime.now(timezone.utc).strftime("advisory-%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
    record = dict(schema="docloop.run/1", id=run_id, kind="render", corpus=corpus, reference=refs[0].identity,
                  subject=subject.identity, judges=[comparator.identity], fontset=fonts["id"],
                  cases=rows, summary=summary)
    if args.baseline:
        if previous is None:
            previous = read(args.baseline)
        check_baseline(previous, record)
    print(f"{run_id}  matching fontsets = {summary['fontsets_match']}")
    for row, job, ref in zip(rows, jobs, refs, strict=True):
        try:
            score(args.out, row, job, ref, fonts, subject, comparator)
        except BatchError as exc:
            row.update(status="error", error=exc.error)
        print(row["case"], row["status"], row.get("metrics", row.get("error")))
    summarize(record, previous)
    validate("loop", "Run", record)
    write(args.out / "run.json", record)
    if previous:
        for item in summary.get("changes", []):
            print(item["case"], "delta", item["delta"])
    return int("error" in summary["counts"])
