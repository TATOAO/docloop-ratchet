"""Connect verified measurements to per-case evidence for the next experiment."""

from statistics import fmean

from .audit import audit
from .protocol import read, require, sha256, write
from .run import check_baseline, evaluate, summarize


def evidence(previous, current, environment, old_hash, new_hash):
    check_baseline(previous, current)
    require(current["summary"]["baseline"] == previous["id"] != current["id"], "wrong baseline link")
    recomputed = {**current, "summary": {}}
    summarize(recomputed, previous)
    require(current["summary"]["changes"] == recomputed["summary"]["changes"], "inconsistent run deltas")
    judge = current["judges"][0]["impl"]
    rows = []
    for old, new in zip(previous["cases"], current["cases"], strict=True):
        before = old["metrics"][judge]
        after = new["metrics"][judge]
        rows.append({
            "case": new["case"], "view": new["view"], "split": new["split"],
            "previous_status": old["status"], "status": new["status"],
            "before": before, "after": after,
            "page_error_change": abs(after["page_count_delta"]) - abs(before["page_count_delta"]),
            "pixel_change": after["pixel_diff_ratio"] - before["pixel_diff_ratio"],
            "first_divergence": new["first_divergence"], "artifacts": new["artifacts"],
        })
    return {
        "advisory": True,
        "baseline": {"id": previous["id"], "sha256": old_hash, "subject": previous["subject"]},
        "candidate": {"id": current["id"], "sha256": new_hash, "subject": current["subject"]},
        "comparator": current["judges"][0], "environment": environment,
        "corpus": current["corpus"], "reference": current["reference"],
        "fontset": current["fontset"], "reference_fontset": current["summary"]["reference_fontset"],
        "cases": rows,
    }


def review(data):
    """List every case, with new losses first. Do not infer XML causes from pixels."""
    rows = sorted(data["cases"], key=lambda r: (
        r["status"] != "ok", r["page_error_change"] > 0 or r["pixel_change"] > 0,
        r["after"]["pixel_diff_ratio"]), reverse=True)
    result = ["# Advisory render comparison", "",
              f'`{data["candidate"]["subject"]["impl"]}` from `{data["baseline"]["subject"]["commit"]}` to '
              f'`{data["candidate"]["subject"]["commit"]}`.',
              "", f'Compared by `{data["comparator"]["impl"]}` at `{data["comparator"]["commit"]}` '
              f'on `{data["environment"]["comparator"]}` against {data["reference"]["build"]}.',
              "", "The comparator remeasured the baseline PDFs before this experiment. "
              "Page error is the absolute page count difference. Pixel values are percentages of the page area. "
              "Positive changes indicate more error.", ""]
    if data["fontset"] != data["reference_fontset"]:
        result += ["**The candidate and reference fontset IDs differ.** Check substitutions in the run record.", ""]
    result += ["| Split | Views | OK before → after | Mean pixel difference before → after | Lower | Same | Higher |",
               "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for split in ("train", "regression"):
        group = [r for r in rows if r["split"] == split]
        if not group:
            continue
        ok = sum(r["previous_status"] == "ok" for r in group), sum(r["status"] == "ok" for r in group)
        before, after = (fmean(r[k]["pixel_diff_ratio"] for r in group) for k in ("before", "after"))
        lower = sum(r["pixel_change"] < 0 for r in group)
        higher = sum(r["pixel_change"] > 0 for r in group)
        result.append(f"| {split} | {len(group)} | {ok[0]} → {ok[1]} | {before:.5%} → {after:.5%} | "
                      f"{lower} | {len(group) - lower - higher} | {higher} |")
    result += ["", "Counts compare only the pixel difference. Inspect partial responses and page errors separately.", ""]
    result += ["| Case | View | Split | Status | Page error change | Before | After | Pixel change (pp) | First difference |",
               "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |"]
    for r in rows:
        first = (r["first_divergence"] or {}).get("kind", "none")
        view = r["view"]["revisions"]
        if view == "markup":
            view += " " + r["view"]["markup_mode"] + (" + comments" if r["view"].get("comments") else "")
        result.append(f'| [`{r["case"]}`]({r["artifacts"]}/comparison/response.json) | {view} | {r["split"]} | '
                      f'{r["previous_status"]} → {r["status"]} | {r["page_error_change"]:+d} | '
                      f'{r["before"]["pixel_diff_ratio"]:.5%} | {r["after"]["pixel_diff_ratio"]:.5%} | '
                      f'{100 * r["pixel_change"]:+.5f} | `{first}` |')
    return "\n".join(result) + "\n"


def checked(args, path, *, rescore=True):
    fingerprint = sha256(path)
    run, env, outputs = audit(path, args.corpus, args.references, rescore=args.comparator if rescore else None)
    require(sha256(path) == fingerprint, "run changed during verification")
    return run, env, outputs, fingerprint


def compare(old, new):
    previous, old_env, old_outputs, old_hash = old
    current, env, outputs, new_hash = new
    require(env == old_env, "comparison environment changed")
    if previous["subject"] == current["subject"]:
        require(old_outputs == outputs, "deterministic replay changed on the same commit")
    return evidence(previous, current, env, old_hash, new_hash)


def verify(args):
    """Remeasure saved runs without a renderer, a policy or access to the original host."""
    current = checked(args, args.record)
    if args.baseline:
        result = compare(checked(args, args.baseline), current)
        require(read(args.record.parent / "iteration.json") == result, "saved comparison changed")
    print(f'Verified advisory measurements for {current[0]["id"]}.')
    return 0


def measure(args):
    """Use paths chosen by the operator and rerun the comparator on saved evidence."""
    old = checked(args, args.baseline) if args.baseline else None
    status = evaluate(args, previous=old[0] if old else None)
    if status:
        return status, None
    current = checked(args, args.out / "run.json", rescore=False)
    result = None
    if old:
        result = compare(old, current)
        write(args.out / "iteration.json", result)
        (args.out / "review.md").write_bytes(review(result).encode())
        print(f'Advisory comparison saved in {args.out / "review.md"}')
    return 0, result


def run(args):
    return measure(args)[0]
