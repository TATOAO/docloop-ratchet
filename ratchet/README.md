# Advisory render loop

Measure a committed renderer against frozen, public Word renders. Ratchet
executes the selected implementations through their batch manifests. Each run
saves the PDFs, responses, comparison reports and a schema-checked
[`docloop.run/1`](https://github.com/TATOAO/docloop-spec/blob/main/06-loop.md)
record. Only capture requires Word.

## Repeat an existing experiment

From the docloop-ratchet checkout, with the workspace prepared below, run

```sh
uv run --project ../docloop-spec python -m ratchet replay ../var/initial
```

This uses the current committed `press-py` and `loupe-pixel` checkouts and writes
a new directory under `../var/initial/runs/`. It leaves the baseline and
reference snapshot untouched. Commit your renderer experiment on its own
branch before replay. The first run on that commit can use the existing
snapshot with Word offline.

Open the new `review.md` to see per-view scores and status changes. A replay
always compares with the original `baseline/run.json`. Use `run --baseline`
to choose another comparison point, or `cycle` to track a local selection.

## Start a workspace

Use Python 3.11+ and uv. Check out docloop-spec, docloop-press and docloop-loupe
next to docloop-ratchet. Run commands from docloop-ratchet. The spec checkout
provides the JSON schemas and the runner's dependencies. For a different
layout, set `DOCLOOP_SPEC` to the absolute spec checkout and use explicit
`--project`, `--subject` and `--comparator` paths with `run`. Only select
trusted implementation directories. A manifest author controls the command
that runs there.

### 1. Make inputs and capture on the reference host

Use an existing, running `word-win` shim. The sample command generates three
small English documents with direct formatting, automatic wrapping and an
explicit page break. These local test inputs have no corpus registration.

```sh
uv run --project ../docloop-spec python -m ratchet sample --out ../var/initial/data
uv run --project ../docloop-spec python -m ratchet reference --corpus ../var/initial/data/corpus.json --out ../var/initial/capture
```

For the paragraph layout experiment, use a separate workspace throughout
and replace the first command with

```sh
uv run --project ../docloop-spec python -m ratchet sample --suite spacing --out ../var/spacing/data
```

This generates 12 training examples and 3 reduced regression controls in a
disposable test directory. They exercise wrapping, direct font size changes,
manual breaks and paragraph spacing on A4, A5 and Letter paper. The inputs
request Arial, Times New Roman and Calibri. The generator keeps the original
script names in source metadata so the previously captured manifest replays
byte for byte. The snapshot's SHA-256 is
`da952fc2646dd066400a89447417a5a132eec176e46ac705ddad3f5b51fc997d`.

Two independent controls use the same commands with separate output
directories. `--suite breaks` covers leading, consecutive and trailing
manual breaks at four sizes in 12 documents. `--suite marks` covers empty
paragraphs and explicit paragraph mark sizes under two line spacing settings
in 6 documents. Both request Arial.

For a separate development machine, copy `data/`, `capture/index.json` and
`capture/refs/` as a unit under `../var/initial/`. The optional capture request
logs contain absolute paths and stay local. Only use snapshots from a trusted
source. Hashes protect against accidental changes. Use the same index for
all runs that share a baseline.

A different public manifest can use the same commands with documents at
`corpus/<sha256>.docx` next to the manifest. Each case must be redistributable
and in train or regression. Use only generated or previously screened public
inputs. The runner does no intake screening. See
[08 §6](https://github.com/TATOAO/docloop-spec/blob/main/08-corpus-intake.md#6-screening).

### 2. Set up the candidate and comparator

```sh
uv sync --project ../docloop-press/press-py --locked
uv sync --project ../docloop-loupe/loupe-pixel --locked
```

Put the explicit, embeddable TrueType files for the candidate in
`../var/initial/fonts/`. The examples request Arial. For a portable smoke
test, this command uses the Vera font distributed with ReportLab. Expect a
substitution warning and a partial result for each sample.

```sh
uv run --project ../docloop-press/press-py --no-sync python -c "from pathlib import Path; import reportlab, shutil; d=Path('../var/initial/fonts'); d.mkdir(parents=True); shutil.copyfile(Path(reportlab.__file__).parent/'fonts/Vera.ttf',d/'Vera.ttf')"
```

Ratchet computes the fontset ID from file digests and verifies a
`fontset.json` manifest when present. Keep fonts and generated output outside
git. Use an empty destination for a new experiment. Each `--out` must be a
new directory.

### 3. Record the baseline and check repeatability

```sh
uv run --project ../docloop-spec python -m ratchet run --corpus ../var/initial/data/corpus.json --references ../var/initial/capture --fonts ../var/initial/fonts --subject ../docloop-press/press-py --comparator ../docloop-loupe/loupe-pixel --out ../var/initial/baseline
uv run --project ../docloop-spec python -m ratchet replay ../var/initial
```

The explicit form of replay is the same `run` command with a fresh `--out`
and `--baseline ../var/initial/baseline/run.json`. Keep the comparator commit,
measurement settings, corpus, reference snapshot, candidate ID and fontset
fixed. A change to any of them requires a new baseline. Replaying identical
commits on the same platform must reproduce the PDFs, reports, statuses and
warnings. A mismatch stops the comparison.

### 4. Verify or reuse a result

Keep the entire run directory including its case files. When given a
baseline, Ratchet checks requests, responses, inputs and hashes, reconstructs
the case records and split means, and reruns the same comparator on the saved
PDFs. Request logs can refer to a previous machine. The verifier uses only
files in the supplied run, corpus and reference directories. A moved workspace
can be checked with the same comparator version, commit and platform.

To check saved measurements without a renderer, font files or Office, run

```sh
uv run --project ../docloop-spec python -m ratchet verify ../var/initial/baseline/run.json --corpus ../var/initial/data/corpus.json --references ../var/initial/capture --comparator ../docloop-loupe/loupe-pixel
```

For a subsequent experiment, pass its `run.json` as the positional argument
and add `--baseline ../var/initial/baseline/run.json` to verify both measurements
and the recorded `iteration.json`. Without a predecessor the verifier checks
the individual run's measurements only. Hashes detect inconsistencies.
Use trusted snapshots and checkouts since these records are unsigned.

### 5. Carry a local baseline forward

Use this optional command only with a trusted, operator-supplied advisory
decision script. The workspace must already contain `data/corpus.json`,
`capture/` and a complete `baseline/` from steps 1–3. The first invocation
uses that baseline. Each invocation creates a new directory under `runs/`.

```sh
uv run --project ../docloop-spec python -m ratchet cycle ../var/spacing --fonts "$FONTSET" --subject ../docloop-press/press-py --comparator ../docloop-loupe/loupe-pixel --policy "$ADVISORY_SCRIPT"
```

Set `FONTSET` to the explicit directory used for the baseline. Set
`ADVISORY_SCRIPT` to a standalone Python script you trust to execute with
your account's permissions. It runs with `python -I -B` and a 30 second
timeout. It reads one UTF-8 JSON object from standard input, the contents of
`iteration.json`. It must print one UTF-8
[`docloop.gate/1`](https://github.com/TATOAO/docloop-spec/blob/main/06-loop.md#6-gate-record)
object to standard output. There is no policy bundled with the runner.

The decision must identify both runs by ID, have `decided_by` set to
`policy`, give a time with a UTC offset, explain its reasons and record a
versioned policy ID starting with `advisory-`. Any cited regression values
must match a measured case. The script owns the scoring criteria. An
acceptance requires the same fontset ID as the reference under
[01 §6](https://github.com/TATOAO/docloop-spec/blob/main/01-protocol.md#6-fontsets).

| Exit | Outcome | Active run |
| --- | --- | --- |
| 0 | Accepted | Candidate |
| 3 | Rejected | Previous baseline |
| 1 | Measurement, verification or decision failed | Unchanged |

On a decision, the run directory gains `gate.json` and `selection.json`.
Ratchet replaces `active.json` atomically and reads it on the next cycle. It
checks the script digest, policy identity, selected run and any acceptance
evidence before proceeding. Use a fresh workspace to change scripts. Retain
evidence for every run. A `.cycle.lock` prevents concurrent writers. After a
forced interruption, check that no cycle is still running before removing
the stale lock. Unselected output directories can be inspected independently.

## Reading the evidence

- The left side is the captured reference. The right side is the candidate.
  Open `run.json` for per-view metrics, statuses, warnings, commit hashes and
  first divergences. Follow each `artifacts` directory to `subject/document.pdf`
  and `comparison/report.json` for the initial implementations.
- Page count delta is signed. Pixel difference ratio measures the fraction of
  differing grey-level pixels at 144 dpi. Visual region count gives the number
  of reported visual differences. Inspect boxes in the report before inferring
  an OOXML cause. Split means weight each case-view equally.
- `summary.changes` gives current minus baseline for each metric and reports
  both statuses. A partial result contributes its usable metrics. An error
  response gives a nonzero exit, records the failed case and suppresses means
  and deltas. Invalid records, missing artifacts and inconsistent provenance
  abort the run.
- `iteration.json` binds the two run IDs and file hashes to a comparator,
  environment, corpus, reference and fontsets. Its `cases` list gives both
  statuses and metric sets, the change in absolute page count error, the
  change in pixel difference ratio, first divergence and artifact directory.
  A positive change means more error. The Markdown review reports the pixel
  change in percentage points.
- A single matching typeface can still give `summary.fontsets_match = false`
  because Word reports the installed fontset. Check this field and the
  substitution warnings before interpreting visual differences.
- All runs are advisory. The comparator is a candidate recorded in the run's
  `judges` field. Official registration, evaluation and gate decisions remain
  separate maintainer work.

## Checks

Offline tests use protocol doubles and the spec schemas. For integration,
also run the commands above against a real reference snapshot.

```sh
uv run --project ../docloop-spec python -m unittest discover -s ratchet -t . -v
uv run --project ../docloop-spec python ../docloop-spec/tools/validate.py 'loop.schema.json#/$defs/Corpus' ../var/initial/data/corpus.json
uv run --project ../docloop-spec python ../docloop-spec/tools/validate.py 'loop.schema.json#/$defs/Run' ../var/initial/baseline/run.json
```
