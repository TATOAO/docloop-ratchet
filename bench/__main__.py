"""Command line for Bench. Run from the docloop-ratchet root: uv run --project bench python -B -m bench."""

import argparse
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[1] / "var" / "bench"
PRESS = HERE.parents[1] / "docloop-press" / "press-py"
LOUPE = HERE.parents[1] / "docloop-loupe" / "loupe-pixel"
PREVIEW_FONTS = HERE.parents[1] / "var" / "initial" / "fonts"


def common(parser):
    parser.add_argument("--workspace", type=Path, default=WORKSPACE)
    parser.add_argument("--ssh-target", default="new_spark")
    parser.add_argument("--win-root", default=r"C:\dev\docloop")
    parser.add_argument("--press", type=Path, default=PRESS)
    parser.add_argument("--loupe", type=Path, default=LOUPE)
    parser.add_argument("--preview-fonts", type=Path, default=PREVIEW_FONTS)


def smoke_remote(args):
    from ratchet.sample import paragraph, store_document

    from .remote import Remote
    from .runner import request, tree_state

    remote = Remote(args.ssh_target, args.win_root, args.workspace / ".ssh")
    status = remote.word_status()
    print("Word worker:", status["state"], status["word_build"], status["fontset"])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        sha, _ = store_document(tmp, paragraph("Bench smoke test. " * 40))
        docx = (tmp / f"{sha}.docx").read_bytes()
        view = {"revisions": "final", "comments": False}
        doc = {"path": "doc.docx", "sha256": sha}
        t = time.monotonic()
        word = remote.word_render(docx, request("renderer", "render", {"document": doc, "outputs": ["pdf"],
                                                                       "view": view}),
                                  "smoke-" + uuid.uuid4().hex[:8], tmp / "word")
        print(f"Word: {word['status']}, {word['result']['page_count']} page(s), {time.monotonic() - t:.1f} s")
        t = time.monotonic()
        fonts = remote.ensure_fonts(status["fontset"])
        print(f"Fonts staged at {fonts} ({time.monotonic() - t:.1f} s)")
        t = time.monotonic()
        tree = tree_state(args.press)
        win_press = remote.ensure_impl(args.press, tree)
        print(f"Press {tree.tree} at {win_press} ({time.monotonic() - t:.1f} s)")
        t = time.monotonic()
        params = {"document": doc, "fontset": {"path": fonts, "id": status["fontset"]}, "outputs": ["pdf"],
                  "view": view}
        press = remote.run_impl(win_press, remote.entry(args.press), docx, request("renderer", "render", params),
                                "smoke-" + uuid.uuid4().hex[:8], tmp / "press")
        print(f"Press: {press['status']}, {press['result']['page_count']} page(s), "
              f"{time.monotonic() - t:.1f} s, warnings {[w['code'] for w in press['warnings']]}")


def serve(args):
    import json
    import os

    import uvicorn

    from .server import load_key

    workspace = args.workspace.resolve()
    config = {"workspace": str(workspace), "ssh_target": args.ssh_target, "win_root": args.win_root,
              "press": str(args.press.resolve()), "loupe": str(args.loupe.resolve()),
              "preview_fonts": str(args.preview_fonts.resolve())}
    os.environ["BENCH_CONFIG"] = json.dumps(config)
    print(f"Bench: http://{args.url_host or args.host}:{args.port}/?key={load_key(workspace)}", flush=True)
    uvicorn.run("bench.server:factory", factory=True, host=args.host, port=args.port, reload=args.reload,
                reload_dirs=[str(HERE)] if args.reload else None, log_level="warning")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bench", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve_cmd = sub.add_parser("serve", help="serve the Bench page")
    common(serve_cmd)
    serve_cmd.add_argument("--host", required=True, help="address to bind, e.g. a Tailscale address")
    serve_cmd.add_argument("--url-host", help="host name to print in the link (default: --host)")
    serve_cmd.add_argument("--port", type=int, default=58710)
    serve_cmd.add_argument("--reload", action="store_true", help="restart when Bench's code changes")
    smoke = sub.add_parser("smoke-remote", help="render one generated document with Word and Press on the host")
    common(smoke)
    args = parser.parse_args(argv)
    if args.command == "smoke-remote":
        smoke_remote(args)
    else:
        serve(args)


if __name__ == "__main__":
    main()
