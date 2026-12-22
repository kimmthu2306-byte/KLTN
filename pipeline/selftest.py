#!/usr/bin/env python3
"""Exercise runner safety behavior using isolated temporary project roots."""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    print(
        "ERROR: PyYAML is required by pipeline/selftest.py. "
        "Install the dependency from requirements.txt in the chosen Python environment.",
        file=sys.stderr,
    )
    raise SystemExit(2)


REAL_PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = Path(__file__).with_name("run_all.py").resolve()


def step(
    step_id: str,
    command: list[str] | str | None,
    outputs: list[Any],
    *,
    depends_on: list[str] | None = None,
    soft_gates: list[str] | None = None,
    kind: str = "AUTO",
    overwrite_behavior: str = "refuse_target",
    shared_dir: list[str] | None = None,
    alternates: list[str] | None = None,
    gate: dict[str, str] | None = None,
    enabled: bool = True,
    csv_dialect: dict[str, str] | None = None,
) -> dict[str, Any]:
    result = {
        "id": step_id,
        "name": f"Selftest {step_id}",
        "kind": kind,
        "command": command,
        "inputs": [],
        "outputs": outputs,
        "optional_outputs": [],
        "depends_on": depends_on or [],
        "soft_gates": soft_gates or [],
        "external_inputs": [],
        "overwrite_behavior": overwrite_behavior,
        "shared_dir": shared_dir or [],
        "alternates": alternates or [],
        "gate": gate,
        "enabled": enabled,
        "confidence": "CHẮC",
        "notes": "Synthetic selftest fixture.",
    }
    if csv_dialect is not None:
        result["csv_dialect"] = csv_dialect
    return result


def write_fixture(
    root: Path,
    steps: list[dict[str, Any]],
    fixture_source: str,
) -> None:
    pipeline_dir = root / "pipeline"
    pipeline_dir.mkdir(parents=True, exist_ok=True)
    (pipeline_dir / "pipeline_config.yaml").write_text(
        yaml.safe_dump(
            {"python": sys.executable, "PDF_INPUT_DIR": "data/raw/pdf"},
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    (pipeline_dir / "steps.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "expected_step_count": len(steps),
                "omitted_external_ids": {"X09": "intentionally omitted in test fixture"},
                "external_inputs": {},
                "steps": steps,
            },
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    (root / "fixture_step.py").write_text(fixture_source, encoding="utf-8")


def invoke(
    root: Path,
    *arguments: str,
    input_text: str | None = None,
) -> tuple[int, str]:
    environment = os.environ.copy()
    environment["PIPELINE_SELFTEST"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [sys.executable, str(RUNNER_PATH), "--root", str(root), *arguments],
        cwd=str(root),
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        input=input_text,
    )
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


FIXTURE_SOURCE = """\
from pathlib import Path
import sys

action = sys.argv[1]
if action == "write":
    target = Path(sys.argv[2])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("selftest output\\n", encoding="utf-8")
elif action == "overwrite":
    protected = Path(sys.argv[2])
    output = Path(sys.argv[3])
    protected.write_text("changed-existing-file-with-a-new-size\\n", encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("declared output\\n", encoding="utf-8")
elif action == "fail":
    raise SystemExit(7)
else:
    raise SystemExit(f"unknown fixture action: {action}")
"""


def create_case(parent: Path, name: str, steps: list[dict[str, Any]]) -> Path:
    root = parent / name
    root.mkdir()
    write_fixture(root, steps, FIXTURE_SOURCE)
    return root


def test_idempotency(parent: Path) -> None:
    a = step("A", [sys.executable, "fixture_step.py", "write", "data/a.txt"], ["data/a.txt"])
    root = create_case(parent, "idempotency", [a])
    code1, out1 = invoke(root, "--only", "A")
    code2, out2 = invoke(root, "--only", "A")
    require(code1 == 0 and "[RAN-OK] A" in out1, "First pass did not run A successfully.")
    require(code2 == 0 and "[SKIP] A" in out2, "Second pass did not skip A.")
    print("PASS idempotency: first run RAN-OK; second run SKIP")


def test_partial_and_refuse_dir(parent: Path) -> None:
    partial = step(
        "P",
        [sys.executable, "fixture_step.py", "write", "data/p2.txt"],
        ["data/p1.txt", "data/p2.txt"],
        overwrite_behavior="overwrite",
    )
    refuse = step(
        "R",
        [sys.executable, "fixture_step.py", "write", "data/refuse/result.txt"],
        [{"path": "data/refuse", "members": ["result.txt"]}],
        overwrite_behavior="refuse_dir",
        shared_dir=["data/refuse"],
    )
    root = create_case(parent, "partial-refuse", [partial, refuse])
    (root / "data" / "p1.txt").parent.mkdir(parents=True)
    (root / "data" / "p1.txt").write_text("existing partial\n", encoding="utf-8")
    (root / "data" / "refuse").mkdir(parents=True)
    code_p, out_p = invoke(root, "--only", "P")
    code_r, out_r = invoke(root, "--only", "R")
    require(code_p == 0 and "[BLOCKED-PARTIAL] P" in out_p, "Partial outputs were not blocked.")
    require(code_r == 0 and "[BLOCKED-PARTIAL] R" in out_r, "Existing refuse_dir was not blocked.")
    require(not (root / "data" / "p2.txt").exists(), "Partial step unexpectedly ran.")
    require(not (root / "data" / "refuse" / "result.txt").exists(), "refuse_dir step unexpectedly ran.")
    print("PASS partial/refuse_dir: both unsafe reruns were blocked")


def test_alternate(parent: Path) -> None:
    item = step(
        "ALT",
        [sys.executable, "fixture_step.py", "write", "data/primary.txt"],
        ["data/primary.txt"],
        alternates=["data/alternate.txt"],
    )
    root = create_case(parent, "alternate", [item])
    (root / "data").mkdir()
    (root / "data" / "alternate.txt").write_text("alternate result\n", encoding="utf-8")
    code, output = invoke(root, "--only", "ALT")
    require(code == 0 and "[BLOCKED-AMBIGUOUS] ALT" in output, "Alternate output was not treated as ambiguous.")
    require(not (root / "data" / "primary.txt").exists(), "Ambiguous step unexpectedly ran.")
    print("PASS alternates: existing alternate blocks execution")


def test_soft_gate(parent: Path) -> None:
    d0 = step(
        "D0",
        "UNRESOLVED: CHECK-ONLY",
        [],
        kind="DIAGNOSTIC",
        gate={"type": "never_run", "reason": "check only"},
        overwrite_behavior="stdout_only",
    )
    child = step(
        "CHILD",
        [sys.executable, "fixture_step.py", "write", "data/child.txt"],
        ["data/child.txt"],
        soft_gates=["D0"],
    )
    root = create_case(parent, "soft-gate", [d0, child])
    code, output = invoke(root, "--from", "D0")
    require(code == 0, "Soft-gate test returned an unexpected failure.")
    require("[BLOCKED] D0" in output and "[RAN-OK] CHILD" in output, "D0 blocked its soft-gated child.")
    print("PASS soft gate: D0 is blocked but does not block the child")


def test_failed_branch_and_independent(parent: Path) -> None:
    failed = step("FAIL", [sys.executable, "fixture_step.py", "fail"], ["data/fail.txt"])
    child = step(
        "CHILD",
        [sys.executable, "fixture_step.py", "write", "data/child.txt"],
        ["data/child.txt"],
        depends_on=["FAIL"],
    )
    independent = step(
        "INDEP",
        [sys.executable, "fixture_step.py", "write", "data/independent.txt"],
        ["data/independent.txt"],
    )
    root = create_case(parent, "failed-branch", [failed, child, independent])
    code, output = invoke(root)
    require(code == 1, "Failed branch did not return exit code 1.")
    require("[FAILED] FAIL" in output, "Failing step was not marked FAILED.")
    require("[BLOCKED] CHILD" in output, "Failed upstream did not block its dependent.")
    require("[RAN-OK] INDEP" in output, "Independent branch did not run.")
    require((root / "data" / "independent.txt").is_file(), "Independent output is missing.")
    print("PASS failed branch: dependent blocked, independent branch ran")


def test_overwrite_detection(parent: Path) -> None:
    item = step(
        "WRITE",
        [sys.executable, "fixture_step.py", "overwrite", "data/protected.txt", "data/declared.txt"],
        ["data/declared.txt"],
    )
    root = create_case(parent, "overwrite", [item])
    (root / "data").mkdir()
    (root / "data" / "protected.txt").write_text("before\n", encoding="utf-8")
    code, output = invoke(root, "--only", "WRITE")
    require(code == 3, "Overwrite detection did not return exit code 3.")
    require("[OVERWRITE DETECTED] WRITE" in output, "Existing-file modification was not detected.")
    print("PASS overwrite detection: modified pre-existing file returns 3")


def test_unresolved(parent: Path) -> None:
    item = step("UNKNOWN", "UNRESOLVED: missing source", ["data/unknown.txt"])
    root = create_case(parent, "unresolved", [item])
    code, output = invoke(root, "--only", "UNKNOWN")
    require(code == 0 and "[UNRESOLVED] UNKNOWN" in output, "UNRESOLVED step was not held.")
    require(not (root / "data" / "unknown.txt").exists(), "UNRESOLVED step unexpectedly ran.")
    print("PASS unresolved: command was never executed")


def test_force_backup_and_rollback(parent: Path) -> None:
    success = step(
        "FORCE",
        [sys.executable, "fixture_step.py", "write", "data/force.txt"],
        ["data/force.txt"],
        overwrite_behavior="overwrite",
    )
    failure = step(
        "ROLLBACK",
        [sys.executable, "fixture_step.py", "fail"],
        ["data/rollback.txt"],
        overwrite_behavior="overwrite",
    )
    root = create_case(parent, "force", [success, failure])
    (root / "data").mkdir()
    (root / "data" / "force.txt").write_text("old force output\n", encoding="utf-8")
    (root / "data" / "rollback.txt").write_text("old rollback output\n", encoding="utf-8")
    force_code, force_output = invoke(
        root, "--only", "FORCE", "--force", "FORCE", input_text="FORCE\n"
    )
    require(force_code == 0 and "[RAN-OK] FORCE" in force_output, "Confirmed force run failed.")
    backups = list((root / "pipeline" / "backups").rglob("force.txt"))
    require(len(backups) == 1, "Force output was not retained in the backup directory.")
    require(backups[0].read_text(encoding="utf-8") == "old force output\n", "Force backup content changed.")
    require(
        (root / "data" / "force.txt").read_text(encoding="utf-8") == "selftest output\n",
        "Successful force run did not retain the new output.",
    )
    rollback_code, rollback_output = invoke(
        root, "--only", "ROLLBACK", "--force", "ROLLBACK", input_text="ROLLBACK\n"
    )
    require(rollback_code == 1 and "[FAILED] ROLLBACK" in rollback_output, "Failed force run was not reported.")
    require(
        (root / "data" / "rollback.txt").read_text(encoding="utf-8") == "old rollback output\n",
        "Failed force run did not restore its previous output.",
    )
    print("PASS force: backup retained and failed rerun rolled back")


def test_force_directory_backup(parent: Path) -> None:
    directory = step(
        "FORCE-DIR",
        [sys.executable, "fixture_step.py", "write", "data/bundle/result.txt"],
        [{"path": "data/bundle", "members": ["result.txt"]}],
        overwrite_behavior="refuse_dir",
        shared_dir=["data/bundle"],
    )
    root = create_case(parent, "force-directory", [directory])
    bundle = root / "data" / "bundle"
    bundle.mkdir(parents=True)
    (bundle / "result.txt").write_text("old declared output\n", encoding="utf-8")
    (bundle / "sibling.txt").write_text("unowned sibling\n", encoding="utf-8")
    code, output = invoke(
        root, "--only", "FORCE-DIR", "--force", "FORCE-DIR",
        input_text="FORCE-DIR\n",
    )
    require(code == 0 and "[RAN-OK] FORCE-DIR" in output, "Directory force run failed.")
    backups = list((root / "pipeline" / "backups").rglob("result.txt"))
    require(len(backups) == 1, "Real output directory was not renamed into the backup.")
    require(
        backups[0].read_text(encoding="utf-8") == "old declared output\n",
        "Directory backup did not preserve the old declared output.",
    )
    require(
        (bundle / "result.txt").read_text(encoding="utf-8") == "selftest output\n"
        and (bundle / "sibling.txt").read_text(encoding="utf-8") == "unowned sibling\n",
        "Successful directory force did not retain new output and restore its sibling.",
    )
    print("PASS force directory: os.rename backup, new output, sibling restored")


def test_optional_output_audit(parent: Path) -> None:
    optional = step("OPTIONAL", None, ["reports/required.txt"], kind="MANUAL")
    optional["optional_outputs"] = ["reports/optional.parquet"]
    root = create_case(parent, "optional-audit", [optional])
    code, output = invoke(root, "--audit", "--deep")
    require(code == 0 and "Audit report:" in output, "Deep audit did not complete.")
    report_path = next((root / "pipeline" / "logs").glob("audit_*.md"))
    report = report_path.read_text(encoding="utf-8")
    require(
        "- Validation: deep (all CSV rows parsed)" in report,
        "Deep audit did not record its validation depth.",
    )
    require(
        "| OPTIONAL (optional_outputs) | `reports/optional.parquet` | OPTIONAL-MISSING |"
        in report,
        "Missing optional output was reported as a required missing output.",
    )
    require(
        "| OPTIONAL (outputs) | `reports/required.txt` | MISSING |" in report,
        "Missing required output was not reported as MISSING.",
    )
    print("PASS optional audit: optional absence is distinct from required missing output")


def test_csv_dialect_and_width(parent: Path) -> None:
    item = step(
        "CSV",
        None,
        ["data/c5.csv", "data/wrong-delimiter.csv", "data/bad-width.csv"],
        kind="MANUAL",
        csv_dialect={"delimiter": ";", "decimal": ","},
    )
    fallback = step("SNIFF", None, ["data/fallback.csv"], kind="MANUAL")
    root = create_case(parent, "csv-dialect", [item, fallback])
    (root / "data").mkdir()
    (root / "data" / "c5.csv").write_text(
        'name;amount;note\n'
        'alpha;1,25;"quoted; delimiter"\n'
        'beta;2,50;"quoted\nmultiline"\n',
        encoding="utf-8",
        newline="",
    )
    (root / "data" / "wrong-delimiter.csv").write_text(
        "name|amount\n"
        "alpha|1.25\n"
        "beta|2.50\n",
        encoding="utf-8",
        newline="",
    )
    (root / "data" / "bad-width.csv").write_text(
        "a;b\n"
        + "".join(f"{index};{index + 1}\n" for index in range(10))
        + "999;1000;1001\n",
        encoding="utf-8",
        newline="",
    )
    (root / "data" / "fallback.csv").write_text(
        "name,amount\nalpha,1.25\nbeta,2.50\n",
        encoding="utf-8",
        newline="",
    )
    code, output = invoke(root, "--audit", "--deep")
    require(code == 0, "CSV dialect audit failed.")
    report_path = next((root / "pipeline" / "logs").glob("audit_*.md"))
    report = report_path.read_text(encoding="utf-8")
    require(
        "| CSV (outputs) | `data/c5.csv` | VALID |" in report
        and "DECLARED delimiter=';', decimal=','" in report,
        "Semicolon CSV with decimal comma and quoted multiline cell was not accepted.",
    )
    require(
        "CSV row 12 has 3 columns; expected 2" in report,
        "Deep validation did not reject a real row-width mismatch.",
    )
    require(
        "CSV delimiter mismatch: declared ';'; consistent alternate delimiter" in report,
        "CSV with a delimiter different from the declared dialect was not rejected.",
    )
    require(
        "| SNIFF (outputs) | `data/fallback.csv` | VALID |" in report
        and "[SNIFFED]" in output,
        "Fallback dialect sniffing did not produce a visible SNIFFED warning.",
    )
    print("PASS CSV dialect: declared dialect, mismatch rejection, deep width, and SNIFFED fallback")


def test_link_safety_and_alternate(parent: Path) -> bool:
    item = step(
        "LINK",
        [sys.executable, "fixture_step.py", "write", "data/alias/out.txt"],
        [{"path": "data/alias", "members": ["out.txt"]}],
        alternates=["data/real"],
        overwrite_behavior="overwrite",
    )
    alternate_self = step(
        "ALTSELF",
        [sys.executable, "fixture_step.py", "write", "data/real/missing.txt"],
        [{"path": "data/real", "members": ["missing.txt"]}],
        alternates=["data/alias"],
    )
    missing = step(
        "LINKMISSING",
        [sys.executable, "fixture_step.py", "write", "data/alias/missing.txt"],
        [{"path": "data/alias", "members": ["missing.txt"]}],
        overwrite_behavior="overwrite",
    )
    root = create_case(parent, "links", [item, alternate_self, missing])
    target = root / "data" / "real"
    target.mkdir(parents=True)
    (target / "out.txt").write_text("same target\n", encoding="utf-8")
    alias = root / "data" / "alias"
    try:
        os.symlink(target, alias, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        print(f"SKIPPED link safety: could not create directory symlink/junction: {exc}")
        return False

    list_code, list_output = invoke(root, "--list", "--only", "LINK")
    require(
        list_code == 0 and "LINK " in list_output and " SKIP " in list_output,
        "Valid output readable through a link was not skipped.",
    )
    missing_code, missing_output = invoke(root, "--list", "--only", "LINKMISSING")
    require(
        missing_code == 0 and "BLOCKED-LINK" in missing_output,
        "A missing output through a link was not blocked from being written.",
    )
    alternate_code, alternate_output = invoke(root, "--list", "--only", "ALTSELF")
    require(
        alternate_code == 0
        and any(
            line.startswith("ALTSELF ") and len(line.split()) >= 3 and line.split()[2] == "RUN"
            for line in alternate_output.splitlines()
        ),
        f"Same-target alternate link was not treated as an independent path: {alternate_output}",
    )
    force_code, force_output = invoke(root, "--only", "LINK", "--force", "LINK")
    require(
        force_code != 0 and "--force refuses link destination" in force_output,
        "--force did not refuse an output path traversing a link.",
    )
    audit_code, audit_output = invoke(root, "--audit", "--deep")
    require(audit_code == 0 and "Audit report:" in audit_output, "Link audit failed.")
    audit = next((root / "pipeline" / "logs").glob("audit_*.md")).read_text(encoding="utf-8")
    require(
        "SAME-TARGET" in audit
        and "| LINK (outputs) | `data/alias/out.txt` | VALID(via-link) |" in audit,
        "Audit did not validate through a link or classify the same target.",
    )
    print("PASS link safety: read-only validation, blocked writes/force, same-target alternate/audit")
    return True


def test_manifest(parent: Path, can_test_link: bool) -> None:
    item = step("BASE", None, [], kind="MANUAL")
    root = create_case(parent, "manifest", [item])
    (root / "data").mkdir()
    original = root / "data" / "original.txt"
    removed = root / "data" / "removed.txt"
    original.write_text("before\n", encoding="utf-8")
    removed.write_text("remove\n", encoding="utf-8")
    (root / ".venv" / "Lib" / "site-packages").mkdir(parents=True)
    (root / ".venv" / "Lib" / "site-packages" / "one.py").write_text("one\n", encoding="utf-8")
    (root / ".venv" / "Lib" / "site-packages" / "two.py").write_text("two\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "package.js").write_text("dependency\n", encoding="utf-8")
    alias: Path | None = None
    if can_test_link:
        target = root / "data" / "target"
        target.mkdir()
        (target / "inside.txt").write_text("not traversed twice\n", encoding="utf-8")
        alias = root / "data" / "alias"
        try:
            os.symlink(target, alias, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            alias = None
            print(f"SKIPPED manifest link entry: could not create symlink/junction: {exc}")

    manifest_code, output = invoke(root, "--manifest")
    require(manifest_code == 0 and "Baseline manifest:" in output, "Manifest generation failed.")
    manifest_file = next((root / "pipeline" / "logs").glob("baseline_manifest_*.csv"))
    with manifest_file.open("r", encoding="utf-8", newline="") as stream:
        line = stream.readline()
        while line.startswith("#"):
            line = stream.readline()
        rows = list(csv.DictReader([line, *stream.readlines()]))
    require(not any(row["path"].startswith("pipeline/") for row in rows), "Manifest included pipeline files.")
    dependency = next((row for row in rows if row["path"] == ".venv"), None)
    require(
        dependency is not None
        and dependency["type"] == "DEPENDENCY-SUMMARY"
        and "files=2" in dependency["details"]
        and not any(row["path"].startswith(".venv/") for row in rows),
        "Dependency directory was not represented by one count/size summary.",
    )
    require(
        any(row["path"] == "node_modules" and row["type"] == "DEPENDENCY-SUMMARY" for row in rows),
        "node_modules was not summarized.",
    )
    if alias is not None:
        alias_rows = [row for row in rows if row["path"] == "data/alias"]
        require(
            len(alias_rows) == 1 and bool(alias_rows[0]["target"]),
            "Manifest did not record link target separately.",
        )
        require(
            not any(row["path"] == "data/alias/inside.txt" for row in rows),
            "Manifest traversed a symlink/junction target.",
        )
    verify_code, verify_output = invoke(root, "--verify-manifest", str(manifest_file))
    require(verify_code == 0 and "NEW=0 | MISSING=0 | CHANGED=0" in verify_output, "Unchanged manifest did not verify cleanly.")
    original.write_text("after-with-different-size\n", encoding="utf-8")
    removed.unlink()
    (root / "data" / "new.txt").write_text("new\n", encoding="utf-8")
    changed_code, changed_output = invoke(root, "--verify-manifest", str(manifest_file))
    require(
        changed_code == 1
        and "[NEW] data/new.txt" in changed_output
        and "[MISSING] data/removed.txt" in changed_output
        and "[CHANGED] data/original.txt" in changed_output,
        "Manifest verification did not report new, missing, and changed files.",
    )
    print("PASS manifest: baseline, verify, and new/missing/changed detection")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run pipeline safety tests in a temporary synthetic project."
    )
    parser.add_argument(
        "--root",
        help="Existing temporary-parent directory (not the real project root).",
    )
    args = parser.parse_args(argv)
    parent = Path(args.root).resolve() if args.root else None
    if parent is not None:
        if parent == REAL_PROJECT_ROOT:
            print("ERROR: --root must not be the real project root.", file=sys.stderr)
            return 2
        if not parent.is_dir():
            print("ERROR: --root must be an existing directory used only as a temp parent.", file=sys.stderr)
            return 2
    try:
        with tempfile.TemporaryDirectory(
            prefix="kltn_pipeline_selftest_",
            dir=str(parent) if parent else None,
        ) as temporary:
            base = Path(temporary)
            test_idempotency(base)
            test_partial_and_refuse_dir(base)
            test_alternate(base)
            test_soft_gate(base)
            test_failed_branch_and_independent(base)
            test_overwrite_detection(base)
            test_unresolved(base)
            test_force_backup_and_rollback(base)
            test_force_directory_backup(base)
            test_optional_output_audit(base)
            test_csv_dialect_and_width(base)
            links_available = test_link_safety_and_alternate(base)
            test_manifest(base, links_available)
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"SELFTEST FAILED: {exc}", file=sys.stderr)
        return 1
    print("SELFTEST PASSED: all synthetic safety checks completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
