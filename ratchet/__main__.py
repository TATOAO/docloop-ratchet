"""Command line for the first advisory render loop."""

import argparse
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from .protocol import BatchError, SPEC
from .reference import capture
from .sample import sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("sample", help="generate synthetic public test inputs")
    demo.add_argument("--suite", choices=("smoke", "spacing", "breaks", "marks"), default="smoke",
                      help="choose the smoke set or a paragraph layout experiment")
    ref = commands.add_parser("reference", help="capture screened public inputs on the reference host")
    run = commands.add_parser("run", help="score a renderer against a captured reference snapshot")
    verify = commands.add_parser("verify", help="remeasure saved PDFs and check the recorded scores")
    verify.add_argument("record", type=Path, help="run.json to verify")
    replay = commands.add_parser("replay", help="rerun the initial Press and Loupe workspace against its baseline")
    replay.add_argument("workspace", type=Path)
    cycle = commands.add_parser("cycle", help="measure and select the next advisory baseline")
    cycle.add_argument("workspace", type=Path, help="directory containing data, capture and baseline")
    cycle.add_argument("--policy", required=True, type=Path, help="trusted operator-supplied advisory Python script")
    for cmd in (demo, ref, run):
        cmd.add_argument("--out", required=True, type=Path, help="new directory")
    for cmd in (ref, run, verify):
        cmd.add_argument("--corpus", required=True, type=Path)
    ref.add_argument("--renderer", type=Path, default=SPEC / "impls/word-win")
    for cmd in (run, verify):
        cmd.add_argument("--references", required=True, type=Path)
        cmd.add_argument("--baseline", type=Path)
    for cmd in (run, cycle):
        cmd.add_argument("--fonts", required=True, type=Path)
        cmd.add_argument("--subject", type=Path, required=True)
    for cmd in (run, verify, cycle):
        cmd.add_argument("--comparator", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "cycle":
            from .cycle import cycle as run_cycle
            return run_cycle(args)
        if args.command == "verify":
            from .iteration import verify as verify_run
            return verify_run(args)
        if args.command == "replay":
            root = Path(__file__).resolve().parents[2]
            args.subject = root / "docloop-press/press-py"
            args.comparator = root / "docloop-loupe/loupe-pixel"
            args.corpus = args.workspace / "data/corpus.json"
            args.references = args.workspace / "capture"
            args.fonts = args.workspace / "fonts"
            args.baseline = args.workspace / "baseline/run.json"
            args.out = args.workspace / "runs" / uuid4().hex[:12]
            print(f"Writing to {args.out}")
        args.out.mkdir(parents=True)
        if args.command == "sample":
            if args.suite in ("breaks", "marks"):
                from .spacing import controls
                controls(args.out, args.suite)
            elif args.suite == "spacing":
                from .spacing import spacing
                spacing(args.out)
            else:
                sample(args.out)
        elif args.command == "reference":
            capture(args)
        else:
            from .iteration import run as run_iteration
            return run_iteration(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, BatchError) as exc:
        print(f"ratchet failed - {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
