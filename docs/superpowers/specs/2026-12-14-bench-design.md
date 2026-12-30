# DocLoop Bench: design

Status: draft for operator review, 2026-12-14. Operator: @TATOAO.

## 1. Intent

DocLoop has four roles that talk only through the protocol in docloop-spec:

| Role | Interface | Today |
|---|---|---|
| D, ground truth | Word on the reference host `new_spark` (`word-win`, role `reference`) | `renderer/1` only |
| A, render | `renderer/1` candidate | `press-py`, level 0, paragraphs only |
| B, edit | `editor/1` candidate | none |
| C, compare | `comparator/1` candidate | `loupe-pixel`, `render` mode only |

Every document X that enters the system should be usable in five ways:

1. D renders X.docx to X.pdf (ground truth).
2. A renders X.docx to X1.pdf.
3. C compares X.pdf with X1.pdf (render mode).
4. B edits X into X2, X3, ... XN, and every edit is recorded as `editor/1` operations.
5. C compares XN.docx with X.docx (content mode), and the result must agree with the recorded operations.

Bench is a workbench that runs these steps on one operator's documents and shows the results in a browser, so the operator can close the development loop: upload a document, see where Press departs from Word, edit it with logged operations, and check the comparator against the log. Agents get the same actions later through MCP. Batch generation of edits comes after manual editing.

Bench is a development tool for one person. It is not a product for the public, and it is not part of the gate.

## 2. Goals

1. Upload a `.docx`; Bench keeps a workspace per document with a tree of versions.
2. Run steps 1 to 3 for any version and show Word and candidate pages side by side, with the comparator's diff regions over them.
3. Edit a version by choosing operations from `docloop-spec/ops/catalog.json` against a text view of the document. Each apply call creates a child version that records its parent, its operations and the editor that ran them.
4. Run the same operations through Word (the reference editor of 04 §5) and compare the candidate editor's output with Word's, as 04 §5 prescribes.
5. Compare a version with its parent in content mode and check the result against the recorded operations (step 5).
6. Run implementations from their working trees, including uncommitted changes, so a change to Press can be seen without a commit.
7. Expose every action through a core API that an MCP server can wrap without changes to the core.

## 3. Non-goals

- Security, accounts, multiple users, public access. Bench binds to the operator's Tailscale address and uses a random access key only to avoid accidents.
- Official evaluation, gate records, registry changes. Bench results are advisory and never feed `ratchet` gate decisions.
- Tracked-change views (`original`, `markup`). Final view only, until an editor and a renderer support more.
- Layout IR above level 0.
- Batch generation of operations and the MCP server (later milestones, see §9), beyond keeping the core ready for them.

## 4. Anti-goals

Bench fails even if it works when:

- **The edit log is derived instead of recorded.** Free typing in a rich-text editor whose log is recovered by diffing would make step 5 check the comparator against itself. Every edit is an explicit operation, written to the log before it runs.
- **Bench reaches inside an implementation.** It calls implementations only through their manifests and the protocol (01), so any renderer, editor or comparator can be swapped in, Word included.
- **Bench results look official.** Runs from dirty working trees or from mismatched fontsets are labelled as such everywhere they appear.

## 5. Constraints

- Code lives in `docloop-ratchet/bench/`, next to `ratchet/` and `intake/`. `ratchet/` exists only on `exp/TATOAO/advisory-loop` (PR #6, unmerged), so `exp/TATOAO/bench` is branched from it and is stacked on that PR.
- Repository content is in English (07 §9). Python 3.11 or newer with uv, like the rest of the workspace.
- Word runs only on `new_spark` (Windows 11 ARM64), reached by SSH (`ssh -o RemoteCommand=none new_spark`; the host's SSH config sets a remote command). The `word-win` worker executes one job at a time.
- The fontset that matches Word (299 files, `sha256:3820a951…`) exists only on `new_spark`. Earlier iterations kept it there: no fonts were copied off the host. A render compared with Word must use that fontset, so the candidate renderer runs on `new_spark` for comparable results. A local Linux render with another fontset is allowed as a quick preview and is labelled "fontset differs".
- `ratchet/protocol.py` refuses dirty working trees and implements only `renderer` and `comparator` calls. Bench needs an invocation path that accepts dirty trees (recording that they were dirty) and adds `editor` (`inspect`, `apply`).
- Word renders take seconds. Every action that runs an implementation is an asynchronous job with a status the UI polls.

## 6. Approaches

1. **One core, two front doors (chosen).** A Python core owns the five steps and the workspace. A thin HTTP layer serves the browser; a thin MCP layer serves agents later. Both call the same core functions, so edits by the operator and by agents land in the same workspace and the same log.
2. **MCP server only, browser speaks MCP.** One layer fewer, but uploads, page images and diff overlays fit tool calls badly, and the UI would be shaped by MCP.
3. **An interactive mode of ratchet (`ratchet serve`).** Reuses the protocol and Word capture code directly, but 07 §3 gives ratchet the iterator and gate role; a workbench for people would blur it.

The operator chose approach 1, located in `docloop-ratchet/bench/`. Bench imports `ratchet` helpers (schema validation, hashing, request building) but keeps its own invocation code and never writes ratchet run or gate records.

## 7. Design

### 7.1 Core actions

The core exposes these actions. HTTP and MCP map onto them one to one.

| Action | Does |
|---|---|
| `upload(file)` | Creates a document workspace and its root version |
| `versions(doc)` | Returns the version tree with parents and operations |
| `render(version, impl)` | D or A: runs a renderer; cached by input hash, implementation, commit or working-tree hash, and fontset |
| `compare_render(left, right)` | C, render mode, on two existing renders |
| `inspect(version)` | `editor/1 inspect`: DocText and formatting, for the text view |
| `apply(version, ops, editor)` | `editor/1 apply`: writes a child version and its log entry |
| `apply_reference(version, ops)` | The same operations through Word (04 §5), stored beside the candidate's child as its reference |
| `compare_content(left, right)` | C, content mode |
| `check_log(version)` | Step 5: compares `compare_content(parent, version)` with the version's operations |
| `job(id)` | Status, log and result of an asynchronous action |

### 7.2 Workspace

Under `var/bench/` in the workspace root, outside every repository (operator's call can move it). One directory per document, named by the SHA-256 of the uploaded file:

```
var/bench/<doc>/
  doc.json                         title, upload time, root version, visibility (see §7.8)
  versions/<vid>/
    doc.docx
    version.json                   parent, ops, editor impl + commit (+ dirty flag), sha256
    reference/doc.docx             Word's result for the same ops (04 §5), when run
  renders/<input-sha>/<impl>/<build-key>/   response.json, PDF, page PNGs
  compares/<key>/                  request, response, report.json
  log.jsonl                        append-only: one line per action, written before it runs, completed after
```

Version IDs are short and sequential per document (`v1`, `v2`, ...); `v1` is the upload.

### 7.3 Running implementations

- Implementations are selected by manifest directory, as in ratchet. Defaults: `press-py`, `loupe-pixel`, `word-win`, and the new editor and content comparator once they exist.
- Local implementations run by subprocess with `request.json` and `--out`, exactly as the protocol says.
- On `new_spark`, Bench copies the needed files over SSH into a scratch directory (the pattern in `var/iteration/replay.py`), runs the shim or the candidate there, and copies back the response and artifacts. Word renders and the comparable Press renders go this way.
- A dirty working tree is allowed for candidates (Press, Loupe, the new editor and comparator). Its key is the commit plus a hash of the tree's tracked and untracked files; results carry `dirty: true` and the UI marks them. The tree is shipped to `new_spark` as a git bundle plus an overlay of changed files, so the implementation's own dirty check still sees it.
- `word-win` is different: its worker runs inside the interactive session from the checkout installed on the host, and is started by the `\docloop\word-worker` scheduled task, which agents must not touch (07 §6.2). Bench treats `word-win` as a fixed service: it calls the installed shim and records commit and dirty flag from the response provenance. Trying an uncommitted change to the worker (in M2) means the operator redeploys it by hand.
- The Word fontset is staged inside `new_spark` for comparable Press renders, as `var/iteration/on_windows.py` does. The Linux preview uses `var/initial/fonts`.

### 7.4 Browser UI

One page, no build step: HTML, CSS and JavaScript modules served by the Bench server. Light and dark themes; usable at phone width for reading, desktop for editing.

```
┌ documents ┐┌ v3 ── Word | press-py (dirty) ── diff overlay [on] ─┐┌ edit ───────────┐
│ report.docx││  page 1                page 1                      ││ text view (DocText)│
│  v1 upload ││  [Word PNG]            [Press PNG + boxes]          ││ selection → op     │
│  ├ v2 replace│ pixel diff 0.84%   page count Δ 0                ││ form from catalog  │
│  └ v3 char.set│                                                   ││ [apply] [+ Word]   │
└────────────┘└──────────────────────────────────────────────────────┘└───────────────────┘
               step 5: content diff vs v2 ── agrees with log ✓ / 1 unexplained diff
```

- Pages are rasterised on the server with pypdfium2, which loupe-pixel already uses. Diff regions come from `report.json`.
- The text view comes from `inspect`. Selecting text yields a DocText range; the operator picks an operation whose catalog `target` type fits, and the form is generated from the catalog entry's `args` schema.
- Manual editing starts with operations that the current renderer can show: `text.insert`, `text.delete`, `text.replace`, `char.set`, `para.set`, `break.insert`. The form generator handles any catalog entry; the list is a default filter.

### 7.5 Step 5, log agreement

The check runs on one edge at a time, parent to child, so the operations' targets are already in the parent's coordinates, which are the left side of the comparison.

- Every diff in the content report must fall inside a range touched by some operation of the edge (no unexplained diffs).
- Every operation with a net effect must be covered by at least one diff (no missed edits). Operations that cancel each other within the edge produce no expected diff.
- Comparison at `granularity: word` widens ranges to whole words; the check widens the operation ranges the same way.

The exact matching rule is a deterministic function with its own tests. Whole-path checks (root against a distant descendant) need operation ranges mapped through intermediate versions and come later.

### 7.6 Server

A small ASGI application (Starlette and uvicorn) bound to an address given at start (the operator uses a Tailscale address), with a random key per start, given only to the operator in the session. Jobs run in a worker thread pool with one queue per host, so Word jobs on `new_spark` run one at a time.

### 7.7 MCP readiness

Core actions take and return JSON-compatible values and file paths inside the workspace, never HTTP objects. The later MCP server (`mcp` Python SDK) registers one tool per action in §7.1 and serves page images as resources.

### 7.8 Documents and visibility

Bench trusts the operator's uploads: there is no screening (08 §6) before Word opens them. Each document carries a `visibility` field from M1 on, `operator` by default, so that the MCP layer in M5 can hide documents from agents (08 §2: private documents never go to agents) without changing the core. The core actions take a caller identity (`operator` or `agent`) from M1 on and filter by it; M1 has only the operator. Real uploads are not used as test data or PR evidence; tests generate their own documents. Whether agents may upload, and what screening their uploads need, is decided in M5.

### 7.9 Edits from descriptions

A third source of edits, after manual and batch: a natural-language description ("make the second heading bold and change quick to slow") that an agent turns into an edit. Each run yields a sample (description, X, log, X', Word renders of both), useful to evaluate agent editors and to feed step 5 with realistic edits.

The log must still be recorded, never derived by our comparator (§4):

- **Route a (planned, M8):** the agent emits catalog operations through MCP; `word-win` executes them. The log is the operation list, written before it runs.
- **Route b (to explore):** the agent drives Word's own UI (computer use, or Word's built-in assistant) with Track Changes on. Word's revision marks (`w:ins`, `w:del`, `w:rPrChange`, 04 §2) are then the log, recorded by Word. This shows actions the catalog lacks. It needs a visible Word session outside the `word-win` worker, which 07 §6.2 forbids to agents today, so it is a class R decision for the maintainer.

A sample records what the agent did, not what the description asked. Whether an edit matches its description is a separate judgement, by a person or a model other than the agent under test.

### 7.10 Several comparators side by side

The comparator is the loop's measuring instrument, and the operator wants several routes explored, including ensembles of small open vision models on `new_spark`'s GPUs. Bench supports this with:

- running N comparators on the same pair, with their diff regions overlaid in per-comparator colours and an agreement table;
- labelled data that no comparator produced: the perturbation set of 05 §5 for render mode (injected at known places), and the edit logs and Word revision marks of §7.9 for content mode;
- a scoreboard per comparator and perturbation kind: detection rate, false positives, localisation error.

Model-assisted comparators follow 05 §4: pinned model hashes, seeds, honest confidence, and standard metric values reproducible by a deterministic algorithm. They are new implementations in `docloop-loupe`. Before using `new_spark`'s GPUs, check which inference stacks run on Windows ARM64 with GPU support, and keep inference from disturbing the Word worker and official evaluations on the same host. Choosing a judge for the gate stays a class J decision of the maintainer; Bench only reports.

## 8. New implementations this needs

| Piece | Where | Notes |
|---|---|---|
| Reference editor: `editor/1` in `word-win` | `docloop-spec/impls/word-win` | `inspect` and `apply`. `apply` runs the catalog's VBA templates (04 §4) on a writable copy in the job directory and saves it there; renders keep opening read-only copies. Both methods need the same DocText-to-Word mapping (02; 04 §4 makes the shim convert anchors to Word ranges), so `inspect` adds little beyond it. It changes what Word is asked to do, so class R. See §12 for the open decision. |
| Candidate editor | `docloop-press`, new implementation directory | Lossless round trip (04 §5) is a different core from layout, so it starts separate from `press-py`. |
| Content comparator | `docloop-loupe`, new implementation directory | `content` mode of 05, DocText-anchored diffs, `redline.docx` later. |
| Reference comparator (optional) | `word-win`, `comparator/1` content mode | `CompareDocuments`, the reference named in 05. |

With the reference editor in place, Word alone can produce edited versions from logged operations. The content comparator and step 5 therefore do not have to wait for the candidate editor.

## 9. Place in the project iteration plan

Proposed milestones, each a set of issues in the repositories where the change lands, tracked from one issue in `docloop-spec` (07 §4.1), like #5 for the first render iteration:

| | Milestone | Repositories |
|---|---|---|
| M0 | First render iteration (#5): review and merge the three PRs and the open findings | press, loupe, ratchet |
| M1 | Bench skeleton: upload, steps 1 to 3, page view | ratchet |
| M2 | Reference editor in `word-win`: DocText mapping and `inspect` (M2a), then `apply` (M2b); manual editing in Bench through Word | spec, ratchet |
| M3 | Content comparator; step 5 on Word-edited versions | loupe, ratchet |
| M4 | Candidate editor; 04 §5 check against the reference editor | press, ratchet |
| M5 | MCP server over the core actions | ratchet |
| M6 | Batch operation generation and review | ratchet |
| M7 | Comparator lab (§7.10): perturbation set, overlay of several comparators, scoreboard; then small vision models one by one. Needs only M1; runs in parallel with M2 | ratchet, loupe |
| M8 | Edits from descriptions, route a (§7.9) | ratchet |

The order of M3 and M4 can swap. The implementation plan for M1 follows this design.

## 10. Decisions

Operator decisions:

- Single user, security not a concern for now; the development loop comes first.
- Manual editing first, batch generation later; both use the same log format.
- MCP compatibility is required.
- Approach 1, in `docloop-ratchet/bench`.
- `word-win` provides `inspect` first, in M2a, before `apply` (resolved 2026-12-14, see §12).
- Edits from descriptions are a third source of samples (§7.9).
- The comparator is to be explored along several routes, including ensembles of small vision models using `new_spark`'s GPUs (§7.10).
- The five steps go into the project iteration plan.

Calls made by Claude, open to correction:

- Edits are `editor/1` operations from the catalog, never free typing (§4).
- Versions form a tree; step 5 checks edges first (§7.5).
- Comparable candidate renders run on `new_spark`, because the Word fontset stays there (§5).
- Dirty working trees are allowed and labelled (§7.3).
- Workspace under `var/bench/`; Starlette and uvicorn; no front-end build step; pypdfium2 for pages.
- The candidate editor and content comparator start as new implementation directories.
- `word-win` is called as an installed service; only candidates run from dirty trees (§7.3).
- The reference editor saves edited copies in its job directory on `new_spark`, through the same worker; there is one Windows host (§8).
- Operator uploads are trusted and not screened; documents carry a visibility flag and actions a caller identity from M1 on (§7.8).

## 11. Left to the builder

- The exact log-agreement matching rule and its tests.
- Cache keys and invalidation details.
- How the text view renders formatting and maps selections to DocText ranges.
- How remote jobs report progress.

## 12. Resolved: who answers `inspect` first

The operator chose the proposal below on 2026-12-14.

**Who answers `inspect` first.** The text view, step 5's coordinates and the structural half of 04 §5 all need `inspect`. Proposed: `word-win` implements it in M2a, before `apply`. The DocText mapping it needs is the same one `apply` needs to turn anchors into Word ranges, so the extra cost is small, and the first coordinates in the system come from the reference. The alternative, an inspect-only candidate editor first, is faster to start but leaves two mappings that must agree with no reference to settle which is wrong.
