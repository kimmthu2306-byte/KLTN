# Pipeline runner

`steps.yaml` is the approved 44-step contract. `run_all.py` is a standard-library
engine that reads that contract with PyYAML and launches commands using
`subprocess` (never a shell and never a project-module import). It does not
install dependencies. PyYAML is already declared in the project
[`requirements.txt`](../requirements.txt); if it is missing from the selected
Python environment, the engine prints an error and exits.

## Quick start after unzipping

Keep the directory structure intact. Prefer excluding `.venv/` from the ZIP
(it is about 480 MB and should be recreated on the receiving computer). In
Windows PowerShell, open the extracted project root and run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe pipeline\run_all.py --list
.\.venv\Scripts\python.exe pipeline\run_all.py --dry-run
.\.venv\Scripts\python.exe pipeline\run_all.py --audit --deep
```

Review the plan before running anything. The default run executes only eligible
steps with missing outputs and skips valid existing outputs:

```powershell
.\.venv\Scripts\python.exe pipeline\run_all.py
```

Some steps are manual, gated, unresolved, or blocked by missing inputs; this is
not a guaranteed one-command end-to-end run. For example, D1 currently lacks
`reports/coverage/clean_all.csv`, while C10 requires a fresh confirmation.
Inspect the `--list`/`--dry-run` reasons rather than forcing a blocked step.

The current project uses Windows junctions. ZIP/extraction tools may not
preserve them, and junctions are not portable to every OS. After extraction,
check the audit's linked outputs before running the pipeline; this workspace
currently reports 37 SKIP and 0 RUN, but the extracted copy may differ. This
workspace's baseline manifest is a local snapshot, not a ZIP integrity check.

## Safe inspection commands

From the project root:

```powershell
python pipeline\run_all.py --list
python pipeline\run_all.py --dry-run
python pipeline\run_all.py --audit
python pipeline\run_all.py --audit --deep
python pipeline\run_all.py --manifest
python pipeline\run_all.py --verify-manifest pipeline\logs\baseline_manifest_<timestamp>.csv
python pipeline\selftest.py
```

`--list` and `--dry-run` are read-only and do not create logs. `--audit` writes
only `pipeline/logs/audit_<timestamp>.md`. `--manifest` writes a SHA-256
baseline CSV below `pipeline/logs/`; it inventories files outside `pipeline/`,
excludes `__pycache__`, records links without traversing them, and summarizes
each `.venv/`, `venv/`, or `node_modules/` directory as one file-count/size row
without per-file hashes.
`--verify-manifest FILE` is read-only and reports NEW, MISSING, and CHANGED
entries. The selftest builds temporary, synthetic projects and does not execute
project steps. Do not run project steps unless separately authorized.
The baseline only establishes a comparison point from its capture time onward;
it cannot prove earlier file history.

The runner invokes Python using `pipeline_config.yaml`. The default `current`
uses the interpreter running `run_all.py`; alternatively, set `python` to an
explicit command or virtualenv interpreter path. Paths in the step manifest are
relative to the project root.
The configured `PDF_INPUT_DIR` is `data/raw/pdf`; the seven PDFs reported
outside the thesis scope are listed in that config. The 13 account/date PDF
mappings remain **SUY LUẬN**, not owner-confirmed. D0 remains CHECK-ONLY and is
never executed.

## Selection and safety behavior

- `--only ID` selects one step. `--from ID` selects that step and its hard/soft
  DAG descendants in topological order.
- `--diagnostics` opts into stdout-only diagnostics; `--only ID` also opts in
  for that selected diagnostic. Their output is written to
  `pipeline/logs/diag_<id>_<timestamp>.txt`. D0 is never run.
- A valid step's own complete outputs produce `SKIP`, even if an upstream step
  is blocked. Upstream failures block only selected descendants that still need
  to run. D0 is a soft gate and does not block D2/D4/D6/E0.
- Existing alternate bundles never substitute for the declared output path.
  If the declared result is missing and a listed alternate exists, the step is
  `BLOCKED-AMBIGUOUS`.
- The runner keeps lexical project paths. Read-only input/output validation may
  read through a junction or symlink and reports `VALID(via-link)`; a complete
  valid linked output is `SKIP`. It never writes, moves, deletes, snapshots, or
  backs up through a link. A missing output through a link is `BLOCKED-LINK`,
  and `--force` refuses linked destinations. An alternate resolving to the
  same target as its declared output is not treated as an independent alternate.
- Missing inputs, unresolved commands, closed gates, partial outputs, and
  existing shared-directory targets are explicit blockers. MANUAL, EXTERNAL,
  DISABLED, and unresolved steps are not run. D9c never contacts Ollama.
- Every project command gets `PYTHONUTF8=1`,
  `PYTHONDONTWRITEBYTECODE=1`, and UTF-8 captured logs. Before and after each
  run the engine snapshots files in `data/`, `outputs/`, `reports/`,
  `ch3_eda/outputs/`, `checksums.txt`, and declared root-level output folders,
  without traversing links or counting a linked target twice.
  It reports existing-file changes as `OVERWRITE DETECTED` and new undeclared
  files as `UNDECLARED WRITE`.
- `--force ID` is limited to enabled AUTO steps with open gates and mutable
  outputs. It refuses any destination that is or traverses a link. It requires
  typing the ID exactly, renames real existing output paths with `os.rename` to
  `pipeline/backups/<timestamp>/<id>/`, rolls them back if execution/output
  validation fails, and records the operation in
  `pipeline/logs/force_<id>_<timestamp>.json`. C10 additionally requires
  `--confirm-regex-reviewed`. Human labels and MANUAL/EXTERNAL/DIAGNOSTIC/
  DISABLED/UNRESOLVED steps cannot be forced.
- `--strict` makes selected BLOCKED states return a nonzero exit code.
  Ordinary blockers are informational. Exit codes are 1 for failed steps and
  3 for detected overwrites (overwrite code takes precedence).
- C8 is `RAN-WARN` only when its command exits nonzero but every required
  output passes validation.

## Validators and reporting

CSV validation uses a declared dialect when present. C5a/C5b declare semicolon
delimiter and comma decimal notation; other CSVs use `csv.Sniffer` as fallback
and emit a visible `[SNIFFED]` warning. `--deep` parses all logical records
with `csv.reader` and checks consistent column counts, including quoted
delimiters and embedded newlines.
JSON is parsed, JSONL is parsed record by
record, Markdown/TXT must be nonempty, PNG/NPZ signatures are checked, and
directory bundles require every declared member. Optional outputs do not
determine SKIP.

`--audit` reports existence, size, mtime, and validator result for every
declared output. It also computes SHA-256 for declared/alternate file pairs and
reports `IDENTICAL`, `DIVERGENT`, `MISSING-ONE-SIDE`, or `MISSING-BOTH`.
Same-target aliases are reported as `JUNCTION-SAME-TARGET` (or
`SYMLINK-SAME-TARGET`) without hashing one physical file as two copies.
Missing optional outputs are labeled `OPTIONAL-MISSING` and do not block a
step. Audit output is written only below `pipeline/logs/`.

## Deliberate gates and unresolved inputs

- D0 is a non-runnable CHECK-ONLY node. Its preflight status is `BLOCKED`.
- D1 remains `BLOCKED-PARTIAL` while `reports/coverage/clean_all.csv` is absent
  and sibling outputs exist.
- D4/D6 positional input lists and D13's `--pred` source remain UNRESOLVED; an
  already-valid output is still skipped.
- D17 remains DISABLED until scope/output paths are confirmed.
- C10 requires fresh `--confirm-regex-reviewed`; old run metadata is not
  confirmation. C11 requires `--allow-legacy-inputs` if it needs to run.
- X09 is intentionally omitted: it does not appear in the approved Phase 2 DAG.
- The engine has no dedicated `RAN-WARN` or `BLOCKED-PARTIAL` output paths for
  ambiguous input histories; the exact reasons are printed and logged.

The approved source inventory is in
[`PHASE2_DAG.md`](./PHASE2_DAG.md), with unowned/alternate artifacts in
[`COVERAGE_ORPHANS.md`](./COVERAGE_ORPHANS.md).
