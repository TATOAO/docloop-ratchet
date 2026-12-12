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
    demo = commands.add_parser("sample", help="generate three synthetic public test inputs")
    ref = commands.add_parser("reference", help="capture screened public inputs on the reference host")
    run = commands.add_parser("run", help="score a renderer against a captured reference snapshot")
    replay = commands.add_parser("replay", help="rerun the initial Press and Loupe workspace against its baseline")
    replay.add_argument("workspace", type=Path)
    for cmd in (demo, ref, run):
        cmd.add_argument("--out", required=True, type=Path, help="new directory")
    for cmd in (ref, run):
        cmd.add_argument("--corpus", required=True, type=Path)
    ref.add_argument("--renderer", type=Path, default=SPEC / "impls/word-win")
    run.add_argument("--references", required=True, type=Path)
    run.add_argument("--fonts", required=True, type=Path)
    run.add_argument("--subject", type=Path, required=True)
    run.add_argument("--comparator", type=Path, required=True)
    run.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    try:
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
            sample(args.out)
        elif args.command == "reference":
            capture(args)
        else:
            from .run import evaluate
            return evaluate(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, BatchError) as exc:
        print(f"ratchet failed - {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
