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
commits on the same platform should give zero deltas.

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
uv run --project ../docloop-spec python -m unittest ratchet.test_loop -v
uv run --project ../docloop-spec python ../docloop-spec/tools/validate.py 'loop.schema.json#/$defs/Corpus' ../var/initial/data/corpus.json
uv run --project ../docloop-spec python ../docloop-spec/tools/validate.py 'loop.schema.json#/$defs/Run' ../var/initial/baseline/run.json
```
