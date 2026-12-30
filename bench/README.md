# Bench

A workbench for the DocLoop development loop. Upload a `.docx`, render it with Word on the reference host and with Press, and look at the two side by side, with Loupe's diff regions drawn over both pages. See the [design](../docs/superpowers/specs/2026-12-14-bench-design.md) for where this is going: editing with logged operations, content comparison, MCP for agents.

Bench is a development tool for one operator. Its results are advisory and never feed the gate.

## Setup

Use Python 3.11 or newer with uv. Check out docloop-spec, docloop-press and docloop-loupe next to docloop-ratchet, and set up press-py and loupe-pixel as their READMEs say. Run every command from the docloop-ratchet root.

```sh
uv sync --locked --project bench
uv run --project bench python -B -m unittest discover -t . -s bench -v
```

Word runs on the reference host. Bench reaches it over SSH (default alias `new_spark`), with key authentication and no prompts, and expects the docloop checkouts under `--win-root` (default `C:\dev\docloop`) with `word-win` installed and its worker running. Check the whole path with

```sh
uv run --project bench python -B -m bench smoke-remote
```

This prints the Word worker's state, then renders one generated document with Word and with Press using Word's fonts.

## Serve

```sh
uv run --project bench python -B -m bench serve --host <address> [--port 58710] [--reload]
```

The command prints the link. Every request needs its key, either as `?key=` once or as the cookie that sets. The key is kept in the workspace, so the link survives restarts. Bind to a private address, such as a Tailscale address. With `--reload`, Bench restarts when its code changes. Jobs that are still running are lost when it restarts, but finished renders stay on disk.

| Option | Default |
|---|---|
| `--workspace` | `../var/bench`, outside every repository |
| `--ssh-target` | `new_spark` |
| `--win-root` | `C:\dev\docloop` |
| `--press`, `--loupe` | the sibling `press-py` and `loupe-pixel` checkouts |
| `--preview-fonts` | `../var/initial/fonts` |

## What runs where

| Button | Steps | Runs on |
|---|---|---|
| Compare with Word | Word render, then a Press render with Word's fontset, then a comparison | Word and Press on the reference host, Loupe locally |
| Local preview | Word render, then a Press render with the preview fonts, then a comparison | Press and Loupe locally |

- **Word** goes through the installed `word-win.exe` only. Bench never touches the worker's scheduled task or Word itself.
- **Fonts.** On first use, Bench copies the host's installed fonts into `<win-root>\var\bench\fonts\…`. It does this only after checking that they match the fontset Word reports, and the fonts stay on the host. The local preview uses other fonts and is labelled "fontset differs". Its numbers do not compare with Word's.
- **Press** runs from its working tree, uncommitted changes included. Bench ships the repository as a git bundle plus the changed and untracked files. It sets each shipped tree up once under `<win-root>\var\bench\impl\…`, and the page marks the render "uncommitted changes" next to the numbers and on every Press page. Only the five newest trees per repository are kept on the host.
- **Cache.** Renders are cached by the document hash, the implementation tree and the fontset, and for Word by its build as well. Running a step again reuses the stored result. Tick **Ignore cache** to render again, for example after the Word worker was redeployed: the Word key does not include the `word-win` commit. A comparison computed from older renders is shown as out of date, without boxes or numbers.

## Workspace

```
var/bench/
  .key                    the access key
  docs/<sha256>/          one directory per uploaded document
    doc.json              title, visibility, root version
    versions/v1/          doc.docx, version.json
    renders/<docx-sha>/<renderer>/<key>/   response, PDF, page images, render.json
    compares/<key>/       Loupe's request, response, report.json, compare.json
    log.jsonl             one line per action
```

Uploads must be ZIP packages that contain `word/document.xml`, up to 32 MiB. Uploading the same file again returns the same document.

## Limits

- Final view only, layout level 0. Press supports only part of DOCX; see its README. Unsupported content, such as tables, makes the Press render `partial` and is listed under warnings.
- On 2026-12-14 a Press render on the reference host took about 30 s and a Word render 13–25 s. The Press time has not been broken down yet.
- One Word job runs at a time.
