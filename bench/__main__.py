"""Command line for Bench. Run from the docloop-ratchet root: uv run --project bench python -B -m bench."""

import argparse


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bench", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="serve the Bench page")
    args = parser.parse_args(argv)
    raise SystemExit(f"{args.command} is not implemented yet")


if __name__ == "__main__":
    main()
