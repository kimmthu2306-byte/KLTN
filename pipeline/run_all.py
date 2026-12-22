#!/usr/bin/env python3
"""Safe, manifest-driven runner for the KLTN project pipeline."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    print(
        "ERROR: PyYAML is required by pipeline/run_all.py. "
        "Install the dependency from requirements.txt in the chosen Python environment.",
        file=sys.stderr,
    )
    raise SystemExit(2)


VALID_KINDS = {"AUTO", "MANUAL", "EXTERNAL", "DIAGNOSTIC", "DISABLED"}
VALID_OVERWRITE = {
    "refuse_dir",
    "refuse_target",
    "overwrite",
    "append",
    "manual",
    "force_flag",
    "stdout_only",
}
BLOCKING_STATES = {
    "BLOCKED",
    "BLOCKED-PARTIAL",
    "BLOCKED-AMBIGUOUS",
    "BLOCKED-LINK",
    "FAILED",
    "UNRESOLVED",
    "DISABLED",
    "NOT-TRACKED",
}
IMMUTABLE_NAME_PARTS = (
    "hand_eval",
    "adjudicated",
    "_filled",
    "labels_v",
    "labels.json",
)
SNAPSHOT_ROOTS = (
    "data",
    "outputs",
    "reports",
    "ch3_eda/outputs",
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SNIFFED_WARNINGS: set[str] = set()


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def emit(message: str, log_file: Any = None) -> None:
    print(message, flush=True)
    if log_file is not None:
        log_file.write(message + "\n")
        log_file.flush()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _link_entry(path: Path) -> tuple[str, str] | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode):
        kind = "SYMLINK"
    elif getattr(path, "is_junction", lambda: False)():
        kind = "JUNCTION"
    elif getattr(info, "st_file_attributes", 0) & 0x400:
        kind = "REPARSE-POINT"
    else:
        return None
    try:
        target = os.readlink(path)
    except OSError as exc:
        target = f"<unavailable: {exc}>"
    return kind, target


def _normalize_absolute(path: str | Path) -> str:
    value = os.fspath(path)
    if os.name == "nt" and value.startswith("\\\\?\\"):
        value = value[4:]
    return os.path.normcase(os.path.abspath(value))


def _link_in_path(path: Path) -> tuple[Path, str, str, Path] | None:
    absolute = Path(os.path.abspath(path))
    current = Path(absolute.anchor)
    parts = absolute.parts[1:]
    for index, part in enumerate(parts):
        current = current / part
        entry = _link_entry(current)
        if entry is None:
            continue
        kind, target = entry
        if target.startswith("<unavailable:"):
            target_path = Path(target)
        else:
            target_value = target[4:] if os.name == "nt" and target.startswith("\\\\?\\") else target
            target_path = Path(target_value)
            if not target_path.is_absolute():
                target_path = current.parent / target_path
            remainder = Path(*parts[index + 1 :])
            target_path = Path(os.path.abspath(target_path / remainder))
        return current, kind, target, target_path
    return None


def _entry_stat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except OSError:
        return None


def _entry_exists(path: Path) -> bool:
    return _link_in_path(path) is not None or _entry_stat(path) is not None


def _entry_is_dir(path: Path) -> bool:
    if _link_in_path(path) is not None:
        return False
    info = _entry_stat(path)
    return info is not None and stat.S_ISDIR(info.st_mode)


def _entry_is_file(path: Path) -> bool:
    if _link_in_path(path) is not None:
        return False
    info = _entry_stat(path)
    return info is not None and stat.S_ISREG(info.st_mode)


def _walk_entries_no_links(
    base: Path,
    exclude: set[Path] | None = None,
) -> list[tuple[Path, os.stat_result, str, str]]:
    entries: list[tuple[Path, os.stat_result, str, str]] = []
    excluded = {_normalize_absolute(path) for path in (exclude or set())}
    base_link = _link_in_path(base)
    if base_link is not None:
        info = _entry_stat(base_link[0])
        if info is not None:
            entries.append((base_link[0], info, base_link[1], base_link[2]))
        return entries
    base_info = _entry_stat(base)
    if base_info is None:
        return entries
    if stat.S_ISREG(base_info.st_mode):
        entries.append((base, base_info, "FILE", ""))
        return entries
    if not stat.S_ISDIR(base_info.st_mode):
        return entries
    pending = [base]
    while pending:
        directory = pending.pop()
        try:
            children = list(os.scandir(directory))
        except OSError:
            continue
        for child in children:
            if child.name == "__pycache__":
                continue
            path = Path(child.path)
            if _normalize_absolute(path) in excluded:
                continue
            info = _entry_stat(path)
            if info is None:
                continue
            link = _link_entry(path)
            if link is not None:
                entries.append((path, info, link[0], link[1]))
            elif stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                entries.append((path, info, "FILE", ""))
    return entries


def _same_link_target(path: Path, alternate: Path) -> bool:
    left_link = _link_in_path(path)
    right_link = _link_in_path(alternate)
    if left_link is None and right_link is None:
        return False
    left_target = left_link[3] if left_link is not None else path
    right_target = right_link[3] if right_link is not None else alternate
    return _normalize_absolute(left_target) == _normalize_absolute(right_target)


def _same_link_classification(path: Path, alternate: Path) -> str:
    left_link = _link_in_path(path)
    right_link = _link_in_path(alternate)
    kinds = {link[1] for link in (left_link, right_link) if link is not None}
    return "JUNCTION-SAME-TARGET" if "JUNCTION" in kinds else "SYMLINK-SAME-TARGET"


def _substitute(value: str, config: dict[str, Any]) -> str:
    result = value
    for key, replacement in config.items():
        if isinstance(replacement, (str, int, float)):
            result = result.replace("{" + str(key) + "}", str(replacement))
    return result


def project_path(root: Path, value: str, config: dict[str, Any]) -> Path:
    expanded = _substitute(value, config)
    candidate = Path(expanded)
    if candidate.is_absolute():
        raise ValueError(f"Absolute project path is not allowed: {value}")
    root_path = Path(os.path.abspath(root))
    lexical = Path(os.path.abspath(root_path / candidate))
    if not _is_within(lexical, root_path):
        raise ValueError(f"Project path escapes root: {value}")
    return lexical


def load_yaml(path: Path, label: str) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except OSError as exc:
        raise ValueError(f"Cannot read {label} at {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {label} at {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} must contain a YAML mapping.")
    return data


def output_entries(step: dict[str, Any], field: str = "outputs") -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for item in step.get(field, []) or []:
        if isinstance(item, str):
            entries.append({"path": item, "members": None})
        elif isinstance(item, dict) and isinstance(item.get("path"), str):
            members = item.get("members")
            if members is not None and (
                not isinstance(members, list)
                or not all(isinstance(member, str) for member in members)
            ):
                raise ValueError(f"{step['id']}: output members must be a list of strings.")
            entries.append({"path": item["path"], "members": members})
        else:
            raise ValueError(f"{step['id']}: invalid output entry: {item!r}")
    return entries


def output_files(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    field: str = "outputs",
) -> list[Path]:
    files: list[Path] = []
    for entry in output_entries(step, field):
        base = project_path(root, entry["path"], config)
        members = entry["members"]
        if members is None:
            files.append(base)
        else:
            for member in members:
                files.append(project_path(root, str(Path(entry["path"]) / member), config))
    return files


def output_roots(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    field: str = "outputs",
) -> list[Path]:
    roots: list[Path] = []
    for entry in output_entries(step, field):
        if entry["members"] is not None:
            roots.append(project_path(root, entry["path"], config))
    return roots


def infer_validator(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".json":
        return "json"
    if suffix == ".jsonl":
        return "jsonl"
    if suffix in {".md", ".txt"}:
        return "text"
    if suffix == ".png":
        return "png"
    if suffix == ".npz":
        return "npz"
    return "nonempty"


def _csv_dialect(
    stream: Any,
    declared: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    if declared is not None:
        delimiter = declared["delimiter"]
        decimal = declared["decimal"]
        return delimiter, decimal, f"DECLARED delimiter={delimiter!r}, decimal={decimal!r}"
    sample = stream.read(65536)
    stream.seek(0)
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        return delimiter, ".", f"SNIFFED delimiter={delimiter!r}"
    except csv.Error:
        return ",", ".", "SNIFFED failed; using comma fallback"


def _consistent_alternate_delimiter(
    sample: str,
    declared_delimiter: str,
    decimal: str,
) -> str | None:
    for candidate in ",;\t|":
        if candidate in {declared_delimiter, decimal}:
            continue
        try:
            rows = list(
                csv.reader(
                    io.StringIO(sample),
                    delimiter=candidate,
                    strict=True,
                )
            )[:8]
        except csv.Error:
            continue
        widths = {len(row) for row in rows}
        if len(rows) >= 3 and len(widths) == 1 and next(iter(widths)) > 1:
            return candidate
    return None


def validate_file(
    path: Path,
    deep: bool = False,
    csv_dialect: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            return False, "missing or not a regular file"
        if info.st_size <= 0:
            return False, "empty file"
        validator = infer_validator(path)
        if validator == "csv":
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                sample = stream.read(65536)
                stream.seek(0)
                delimiter, decimal, dialect_note = _csv_dialect(stream, csv_dialect)
                if csv_dialect is None:
                    warning_key = f"{_normalize_absolute(path)}|{dialect_note}"
                    if warning_key not in _SNIFFED_WARNINGS:
                        print(
                            f"[SNIFFED] {path}: {dialect_note}",
                            file=sys.stderr,
                        )
                        _SNIFFED_WARNINGS.add(warning_key)
                reader = csv.reader(stream, delimiter=delimiter, strict=True)
                try:
                    header = next(reader)
                except StopIteration:
                    return False, "CSV has no header"
                if not header or not any(cell.strip() for cell in header):
                    return False, "CSV header is empty"
                if csv_dialect is not None and len(header) == 1:
                    alternate = _consistent_alternate_delimiter(
                        sample, delimiter, decimal
                    )
                    if alternate is not None:
                        return (
                            False,
                            f"CSV delimiter mismatch: declared {delimiter!r}; "
                            f"consistent alternate delimiter {alternate!r}",
                        )
                if deep:
                    width = len(header)
                    for row_number, row in enumerate(reader, start=2):
                        if len(row) != width:
                            return False, f"CSV row {row_number} has {len(row)} columns; expected {width}"
            return True, f"CSV header valid ({dialect_note})" if not deep else f"CSV parsed ({dialect_note})"
        if validator == "json":
            with path.open("r", encoding="utf-8") as stream:
                json.load(stream)
            return True, "JSON parsed"
        if validator == "jsonl":
            with path.open("r", encoding="utf-8") as stream:
                count = 0
                for line_number, line in enumerate(stream, start=1):
                    if not line.strip():
                        continue
                    try:
                        json.loads(line)
                    except json.JSONDecodeError as exc:
                        return False, f"invalid JSONL at line {line_number}: {exc.msg}"
                    count += 1
                if count == 0:
                    return False, "JSONL has no records"
            return True, "JSONL parsed"
        if validator == "png":
            with path.open("rb") as stream:
                if stream.read(len(PNG_SIGNATURE)) != PNG_SIGNATURE:
                    return False, "invalid PNG signature"
            return True, "PNG signature valid"
        if validator == "npz":
            with path.open("rb") as stream:
                if stream.read(4) not in {b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"}:
                    return False, "invalid ZIP/NPZ signature"
            return True, "NPZ signature valid"
        return True, "nonempty"
    except (OSError, UnicodeError, csv.Error, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        return False, f"validation error: {exc}"


def validate_output_contract(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    deep: bool = False,
) -> dict[str, Any]:
    required = output_files(root, step, config)
    csv_dialect = step.get("csv_dialect")
    results = [(path, *validate_file(path, deep, csv_dialect)) for path in required]
    all_valid = bool(required) and all(ok for _, ok, _ in results)
    existing = [path for path, _, _ in results if _entry_exists(path)]
    invalid = [(path, reason) for path, ok, reason in results if not ok]
    return {
        "all_valid": all_valid,
        "required": required,
        "existing": existing,
        "invalid": invalid,
        "results": results,
    }


def output_link_details(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    details: set[str] = set()
    for path in output_files(root, step, config):
        link = _link_in_path(path)
        if link is not None:
            details.add(
                f"{_relative(root, path)} traverses {link[1]} "
                f"{_relative(root, link[0])} -> {link[2]}"
            )
    return sorted(details)


def validate_input_spec(
    root: Path,
    spec: Any,
    config: dict[str, Any],
    deep: bool = False,
) -> list[str]:
    if isinstance(spec, str):
        path = project_path(root, spec, config)
        link = _link_in_path(path)
        effective = link[3] if link is not None else path
        if _entry_is_dir(effective):
            has_files = any(kind == "FILE" for _, _, kind, _ in _walk_entries_no_links(effective))
            return [] if has_files else [f"{spec}: directory missing or empty"]
        valid, reason = validate_file(path, deep)
        return [] if valid else [f"{spec}: {reason}"]
    if isinstance(spec, dict) and isinstance(spec.get("glob"), str):
        pattern = _substitute(spec["glob"], config)
        glob_path = project_path(root, pattern, config)
        matches = sorted(glob_path.parent.glob(glob_path.name))
        minimum = int(spec.get("min_matches", 1))
        if len(matches) < minimum:
            return [f"{pattern}: matched {len(matches)} files; expected at least {minimum}"]
        errors: list[str] = []
        for path in matches:
            valid, reason = validate_file(path, deep)
            if not valid:
                errors.append(f"{_relative(root, path)}: {reason}")
        return errors
    return [f"invalid input declaration: {spec!r}"]


def validate_inputs(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    deep: bool = False,
) -> list[str]:
    errors: list[str] = []
    for spec in step.get("inputs", []) or []:
        errors.extend(validate_input_spec(root, spec, config, deep))
    return errors


def path_has_files(path: Path) -> bool:
    if _link_in_path(path) is not None:
        return False
    if _entry_is_file(path):
        return True
    if not _entry_is_dir(path):
        return False
    return any(kind == "FILE" for _, _, kind, _ in _walk_entries_no_links(path))


def alternates_present(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    present: list[str] = []
    for alternate in step.get("alternates", []) or []:
        value = alternate["path"] if isinstance(alternate, dict) else alternate
        path = project_path(root, str(value), config)
        if any(
            _same_link_target(project_path(root, entry["path"], config), path)
            or _same_link_target(path, project_path(root, entry["path"], config))
            or _normalize_absolute(project_path(root, entry["path"], config))
            == _normalize_absolute(path)
            for entry in output_entries(step)
        ):
            continue
        if path_has_files(path):
            present.append(str(value))
    return present


def shared_conflicts(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    own_files = {
        path
        for path in output_files(root, step, config)
        + output_files(root, step, config, "optional_outputs")
    }
    own_roots = {
        path
        for path in output_roots(root, step, config)
        + output_roots(root, step, config, "optional_outputs")
    }
    conflicts: list[str] = []
    for shared in step.get("shared_dir", []) or []:
        directory = project_path(root, str(shared), config)
        link = _link_in_path(directory)
        if link is not None:
            conflicts.append(f"{shared} ({link[1].lower()} -> {link[2]})")
            continue
        if not _entry_is_dir(directory):
            continue
        for path, _, kind, _ in _walk_entries_no_links(directory):
            if kind in {"JUNCTION", "SYMLINK", "REPARSE-POINT"}:
                conflicts.append(f"{_relative(root, path)} ({kind.lower()})")
                continue
            if kind != "FILE":
                continue
            if path in own_files or any(_is_within(path, output_root) for output_root in own_roots):
                continue
            conflicts.append(_relative(root, path))
    return sorted(set(conflicts))


def gate_error(step: dict[str, Any], args: argparse.Namespace) -> str | None:
    gate = step.get("gate")
    if not isinstance(gate, dict):
        return None
    gate_type = gate.get("type")
    if gate_type == "never_run":
        return str(gate.get("reason", "step is check-only"))
    if gate_type == "disabled":
        return str(gate.get("reason", "step is disabled"))
    if gate_type == "unresolved":
        return str(gate.get("reason", "step has unresolved configuration"))
    if gate_type == "confirm_regex" and not args.confirm_regex_reviewed:
        return "requires --confirm-regex-reviewed"
    if gate_type == "allow_legacy_inputs" and not args.allow_legacy_inputs:
        return "requires --allow-legacy-inputs"
    if gate_type in {"manual", "external_never_auto"}:
        return str(gate.get("reason", gate_type))
    return None


def command_is_resolved(command: Any) -> bool:
    if command is None:
        return False
    if isinstance(command, str):
        return not command.strip().upper().startswith("UNRESOLVED")
    return (
        isinstance(command, list)
        and bool(command)
        and all(isinstance(part, str) for part in command)
    )


def initial_state(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    args: argparse.Namespace,
    selected_ids: set[str],
    states: dict[str, str],
    deep: bool,
    force_id: str | None = None,
) -> tuple[str, str]:
    step_id = step["id"]
    if not step.get("enabled", True) or step["kind"] == "DISABLED":
        return "DISABLED", "step is disabled"

    check = validate_output_contract(root, step, config, deep)
    if check["all_valid"] and step_id != force_id:
        return "SKIP", "all required outputs exist and validate"

    if step_id == "D0":
        return "BLOCKED", "CHECK-ONLY; D0 is never run"

    linked_outputs = output_link_details(root, step, config)
    if linked_outputs:
        prefix = "--force refuses link destination: " if step_id == force_id else "runner will not write through output links: "
        return "BLOCKED-LINK", prefix + "; ".join(linked_outputs)

    alternate_paths = alternates_present(root, step, config)
    if alternate_paths and not check["all_valid"]:
        return "BLOCKED-AMBIGUOUS", "declared output is incomplete; alternate exists: " + ", ".join(alternate_paths)

    if step["kind"] == "DIAGNOSTIC":
        allowed = args.diagnostics or args.only == step_id
        if not allowed:
            return "NOT-TRACKED", "stdout-only diagnostic; use --diagnostics or --only"

    gate_reason = gate_error(step, args)
    if gate_reason:
        if isinstance(step.get("gate"), dict) and step["gate"].get("type") == "unresolved":
            return "UNRESOLVED", gate_reason
        return "BLOCKED", gate_reason

    if not command_is_resolved(step.get("command")):
        return "UNRESOLVED", str(step.get("command") or "no command is defined")

    if step.get("outputs") and check["existing"] and step_id != force_id:
        details = "; ".join(f"{_relative(root, path)}: {reason}" for path, reason in check["invalid"])
        return "BLOCKED-PARTIAL", details or "some required output is already present"

    if step["kind"] != "AUTO" and step["kind"] != "DIAGNOSTIC":
        return "BLOCKED", f"{step['kind']} steps are never run by the engine"

    input_errors = validate_inputs(root, step, config, deep)
    if input_errors:
        return "BLOCKED", "missing/invalid inputs: " + "; ".join(input_errors)

    for dependency in step.get("depends_on", []) or []:
        state = states.get(dependency)
        if state is None:
            return "BLOCKED", f"dependency {dependency} has no resolved state"
        if state in BLOCKING_STATES:
            return "BLOCKED", f"required dependency {dependency} is {state}"
        if dependency not in selected_ids and state == "RUN":
            return "BLOCKED", f"dependency {dependency} needs RUN but is outside the selection"

    if step_id != force_id:
        if step["overwrite_behavior"] == "refuse_dir":
            existing_dirs = [
                str(shared)
                for shared in (step.get("shared_dir", []) or [])
                if _entry_exists(project_path(root, str(shared), config))
            ]
            if existing_dirs:
                return "BLOCKED-PARTIAL", "refuse_dir destination already exists: " + ", ".join(existing_dirs)
        conflicts = shared_conflicts(root, step, config)
        if conflicts:
            return "BLOCKED-PARTIAL", "shared output directory contains protected files: " + ", ".join(conflicts[:8])

    if step.get("outputs") and not output_files(root, step, config):
        return "UNRESOLVED", "no required output paths are declared"
    return "RUN", "all run preconditions are satisfied"


def all_step_states(
    root: Path,
    ordered: list[dict[str, Any]],
    config: dict[str, Any],
    args: argparse.Namespace,
    selected_ids: set[str],
    deep: bool,
    force_id: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    states: dict[str, str] = {}
    reasons: dict[str, str] = {}
    for step in ordered:
        state, reason = initial_state(
            root, step, config, args, selected_ids, states, deep, force_id
        )
        states[step["id"]] = state
        reasons[step["id"]] = reason
    return states, reasons


def topological_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {step["id"]: step for step in steps}
    order_index = {step["id"]: index for index, step in enumerate(steps)}
    incoming: dict[str, set[str]] = {}
    for step in steps:
        incoming[step["id"]] = set(step.get("depends_on", []) or []) | set(step.get("soft_gates", []) or [])
    ready = sorted((key for key, deps in incoming.items() if not deps), key=lambda key: order_index[key])
    result: list[dict[str, Any]] = []
    while ready:
        current = ready.pop(0)
        result.append(by_id[current])
        for step_id in incoming:
            if current in incoming[step_id]:
                incoming[step_id].remove(current)
                if not incoming[step_id] and by_id[step_id] not in result and step_id not in ready:
                    ready.append(step_id)
                    ready.sort(key=lambda key: order_index[key])
    if len(result) != len(steps):
        raise ValueError("DAG contains a dependency cycle.")
    return result


def validate_manifest(data: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    steps = data.get("steps")
    if not isinstance(steps, list):
        raise ValueError("steps.yaml must contain a steps list.")
    expected_count = int(data.get("expected_step_count", 44))
    if len(steps) != expected_count:
        raise ValueError(f"steps.yaml declares {len(steps)} steps; expected_step_count is {expected_count}.")
    external = data.get("external_inputs", {})
    if not isinstance(external, dict):
        raise ValueError("external_inputs must be a mapping.")
    if "X09" in external:
        raise ValueError("X09 is intentionally omitted and must not be added as an external input.")
    omitted = data.get("omitted_external_ids", {})
    if "X09" not in omitted:
        raise ValueError("steps.yaml must document the intentional omission of X09.")
    by_id: dict[str, dict[str, Any]] = {}
    required_fields = {
        "id", "name", "kind", "command", "inputs", "outputs", "optional_outputs",
        "depends_on", "soft_gates", "external_inputs", "overwrite_behavior",
        "shared_dir", "alternates", "gate", "enabled", "confidence", "notes",
    }
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("Every step must be a YAML mapping.")
        missing_fields = required_fields - set(step)
        if missing_fields:
            raise ValueError(f"Step is missing fields {sorted(missing_fields)}: {step.get('id', '?')}")
        step_id = step["id"]
        if not isinstance(step_id, str) or step_id in by_id:
            raise ValueError(f"Missing or duplicate step ID: {step_id!r}")
        if step["kind"] not in VALID_KINDS:
            raise ValueError(f"{step_id}: unsupported kind {step['kind']!r}")
        if step["overwrite_behavior"] not in VALID_OVERWRITE:
            raise ValueError(f"{step_id}: unsupported overwrite_behavior {step['overwrite_behavior']!r}")
        if not isinstance(step["inputs"], list) or not isinstance(step["outputs"], list):
            raise ValueError(f"{step_id}: inputs and outputs must be lists.")
        if "csv_dialect" in step:
            dialect = step["csv_dialect"]
            if (
                not isinstance(dialect, dict)
                or not isinstance(dialect.get("delimiter"), str)
                or len(dialect["delimiter"]) != 1
                or not isinstance(dialect.get("decimal"), str)
                or len(dialect["decimal"]) != 1
            ):
                raise ValueError(
                    f"{step_id}: csv_dialect must define one-character delimiter and decimal."
                )
        by_id[step_id] = step
    for step in steps:
        step_id = step["id"]
        for dependency in (step.get("depends_on", []) or []) + (step.get("soft_gates", []) or []):
            if dependency not in by_id:
                raise ValueError(f"{step_id}: unknown dependency ID {dependency!r}")
        for external_id in step.get("external_inputs", []) or []:
            if external_id not in external:
                raise ValueError(f"{step_id}: unknown external input ID {external_id!r}")
        output_entries(step)
        output_entries(step, "optional_outputs")
    return steps, external


def load_project(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    pipeline_dir = root / "pipeline"
    config = load_yaml(pipeline_dir / "pipeline_config.yaml", "pipeline_config.yaml")
    if not isinstance(config.get("python"), str) or not config["python"].strip():
        raise ValueError("pipeline_config.yaml must define a nonempty 'python' command.")
    if config["python"].strip().lower() == "current":
        config["python"] = sys.executable
    steps_data = load_yaml(pipeline_dir / "steps.yaml", "steps.yaml")
    steps, external = validate_manifest(steps_data)
    ordered = topological_steps(steps)
    return ordered, config, external


def select_steps(
    ordered: list[dict[str, Any]],
    only_id: str | None,
    from_id: str | None,
) -> list[dict[str, Any]]:
    by_id = {step["id"]: step for step in ordered}
    if only_id:
        if only_id not in by_id:
            raise ValueError(f"Unknown --only step: {only_id}")
        return [by_id[only_id]]
    if not from_id:
        return ordered
    if from_id not in by_id:
        raise ValueError(f"Unknown --from step: {from_id}")
    descendants = {from_id}
    changed = True
    while changed:
        changed = False
        for step in ordered:
            dependencies = set(step.get("depends_on", []) or []) | set(step.get("soft_gates", []) or [])
            if step["id"] not in descendants and dependencies.intersection(descendants):
                descendants.add(step["id"])
                changed = True
    return [step for step in ordered if step["id"] in descendants]


def format_command(step: dict[str, Any], config: dict[str, Any]) -> list[str]:
    command = step.get("command")
    if not isinstance(command, list) or not command:
        raise ValueError(f"{step['id']}: command is not an executable argument list.")
    return [_substitute(part, config) for part in command]


def snapshot_roots(root: Path, steps: list[dict[str, Any]], config: dict[str, Any]) -> list[Path]:
    roots = [project_path(root, item, config) for item in SNAPSHOT_ROOTS]
    roots.append(project_path(root, "checksums.txt", config))
    for step in steps:
        for output in output_files(root, step, config) + output_files(root, step, config, "optional_outputs"):
            if output == root / "checksums.txt":
                continue
            relative = output.relative_to(root)
            first = relative.parts[0] if relative.parts else ""
            if first and first not in {"data", "outputs", "reports", "ch3_eda"}:
                candidate = root / first
                if _entry_is_dir(candidate) or _link_in_path(candidate) is not None:
                    roots.append(candidate)
    return sorted(set(roots), key=lambda path: str(path))


def snapshot(
    root: Path,
    steps: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, tuple[int, int, str, str]]:
    found: dict[str, tuple[int, int, str, str]] = {}
    for base in snapshot_roots(root, steps, config):
        for path, info, kind, target in _walk_entries_no_links(base):
            if "__pycache__" in path.parts:
                continue
            found[_relative(root, path)] = (info.st_size, info.st_mtime_ns, kind, target)
    return found


def declared_write(path: Path, root: Path, step: dict[str, Any], config: dict[str, Any]) -> bool:
    lexical = Path(os.path.abspath(path))
    for output_path in output_files(root, step, config) + output_files(root, step, config, "optional_outputs"):
        if lexical == output_path:
            return True
    for output_root in output_roots(root, step, config) + output_roots(root, step, config, "optional_outputs"):
        if _is_within(lexical, output_root):
            return True
    return False


def compare_snapshots(
    before: dict[str, tuple[int, int, str, str]],
    after: dict[str, tuple[int, int, str, str]],
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    intentional_force_paths: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    intentional_force_paths = intentional_force_paths or set()
    overwritten = [
        path
        for path, old_value in before.items()
        if path not in after or (after[path] != old_value and path not in intentional_force_paths)
    ]
    undeclared = [
        path
        for path in after
        if path not in before and not declared_write(root / path, root, step, config)
    ]
    return sorted(overwritten), sorted(undeclared)


def immutable_output(step: dict[str, Any], root: Path, config: dict[str, Any]) -> str | None:
    for path in output_files(root, step, config) + output_files(root, step, config, "optional_outputs"):
        name = path.name.lower()
        if any(part in name for part in IMMUTABLE_NAME_PARTS):
            return _relative(root, path)
    if step["kind"] != "AUTO":
        return f"{step['kind']} step"
    return None


def force_confirmation(step_id: str) -> bool:
    try:
        answer = input(f"Type exactly '{step_id}' to confirm --force: ")
    except EOFError:
        return False
    return answer.strip() == step_id


def force_backup_paths(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
) -> list[Path]:
    paths: list[Path] = []
    if step["overwrite_behavior"] == "refuse_dir":
        for shared in step.get("shared_dir", []) or []:
            path = project_path(root, str(shared), config)
            if _entry_exists(path):
                paths.append(path)
    else:
        for path in output_files(root, step, config) + output_files(root, step, config, "optional_outputs"):
            if _entry_exists(path):
                paths.append(path)
    unique: list[Path] = []
    for path in sorted(set(paths), key=lambda item: (len(item.parts), str(item))):
        if not any(_is_within(path, existing) for existing in unique):
            unique.append(path)
    return unique


def _remove_path_no_follow(path: Path) -> None:
    link = _link_in_path(path)
    if link is not None:
        if link[0] != Path(os.path.abspath(path)):
            raise OSError(f"refusing to remove a path through {link[1]}: {link[0]}")
        if link[1] == "JUNCTION" or link[1] == "REPARSE-POINT":
            os.rmdir(path)
        else:
            os.unlink(path)
        return
    info = _entry_stat(path)
    if info is None:
        return
    if stat.S_ISDIR(info.st_mode):
        with os.scandir(path) as children:
            for child in children:
                _remove_path_no_follow(Path(child.path))
        os.rmdir(path)
    else:
        os.unlink(path)


def backup_existing(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
) -> tuple[Path, list[tuple[Path, Path]]]:
    backup_root = root / "pipeline" / "backups" / timestamp() / step["id"]
    moved: list[tuple[Path, Path]] = []
    paths = force_backup_paths(root, step, config)
    for index, original in enumerate(paths):
        link = _link_in_path(original)
        if link is not None:
            raise ValueError(f"--force refuses link destination: {original} traverses {link[1]} at {link[0]}")
        if not (_entry_is_file(original) or _entry_is_dir(original)):
            raise ValueError(f"--force can back up only a real file or directory: {original}")
        destination = backup_root / f"item_{index:03d}" / original.relative_to(root)
        if _link_in_path(destination) is not None:
            raise ValueError(f"--force backup destination traverses a link: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.rename(original, destination)
        moved.append((original, destination))
    return backup_root, moved


def _owned_relative_files(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    output_root: Path,
) -> set[str]:
    owned: set[str] = set()
    for path in output_files(root, step, config) + output_files(root, step, config, "optional_outputs"):
        if _is_within(path, output_root):
            owned.add(path.relative_to(output_root).as_posix())
    return owned


def restore_unowned_from_directory_backups(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    moved: list[tuple[Path, Path]],
) -> list[str]:
    collisions: list[str] = []
    for original, backup in moved:
        if not _entry_is_dir(backup):
            continue
        owned = _owned_relative_files(root, step, config, original)
        for old_file, _, kind, _ in _walk_entries_no_links(backup):
            if kind != "FILE":
                continue
            relative = old_file.relative_to(backup).as_posix()
            if relative in owned:
                continue
            destination = original / Path(*relative.split("/"))
            if _entry_exists(destination):
                collisions.append(_relative(root, destination))
                continue
            if _link_in_path(destination) is not None:
                collisions.append(f"{_relative(root, destination)} (link in destination path)")
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.rename(old_file, destination)
    return collisions


def restore_force_backup(
    root: Path,
    moved: list[tuple[Path, Path]],
    step: dict[str, Any],
    config: dict[str, Any],
    rollback: bool,
) -> list[str]:
    errors: list[str] = []
    for original, backup in reversed(moved):
        if not _entry_exists(backup):
            continue
        try:
            if rollback:
                if _entry_exists(original):
                    _remove_path_no_follow(original)
                if _link_in_path(original) is not None:
                    raise OSError(f"refusing to restore through a link: {original}")
                original.parent.mkdir(parents=True, exist_ok=True)
                os.rename(backup, original)
            elif _entry_is_dir(original) and _entry_is_dir(backup):
                # Preserve the new step outputs while restoring old sibling files.
                for old_file, _, kind, _ in _walk_entries_no_links(backup):
                    if kind != "FILE":
                        continue
                    relative = old_file.relative_to(backup).as_posix()
                    if relative in _owned_relative_files(root, step, config, original):
                        continue
                    destination = original / Path(*relative.split("/"))
                    if _entry_exists(destination):
                        errors.append(_relative(root, destination))
                        continue
                    if _link_in_path(destination) is not None:
                        errors.append(f"{_relative(root, destination)} (link in destination path)")
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(old_file, destination)
        except OSError as exc:
            errors.append(f"{original}: {exc}")
    return errors


def remove_unbacked_force_outputs(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    moved: list[tuple[Path, Path]],
) -> list[str]:
    errors: list[str] = []
    backed = [original for original, _ in moved]
    if step["overwrite_behavior"] == "refuse_dir":
        candidates = output_roots(root, step, config) + [
            project_path(root, str(shared), config)
            for shared in (step.get("shared_dir", []) or [])
        ] + output_roots(
            root, step, config, "optional_outputs"
        )
    else:
        candidates = output_files(root, step, config) + output_files(
            root, step, config, "optional_outputs"
        )
    for path in candidates:
        if not _entry_exists(path):
            continue
        if any(path == old or _is_within(path, old) for old in backed):
            continue
        try:
            _remove_path_no_follow(path)
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    return errors


def write_force_record(
    root: Path,
    step: dict[str, Any],
    backup_root: Path,
    moved: list[tuple[Path, Path]],
    status: str,
    command: list[str],
    rollback_errors: list[str],
) -> Path:
    log_dir = root / "pipeline" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"force_{step['id']}_{timestamp()}.json"
    payload = {
        "step_id": step["id"],
        "status": status,
        "command": command,
        "backup_root": _relative(root, backup_root),
        "moved": [
            {"original": _relative(root, original), "backup": _relative(root, backup)}
            for original, backup in moved
        ],
        "rollback_errors": rollback_errors,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def run_command(
    root: Path,
    step: dict[str, Any],
    config: dict[str, Any],
    log_file: Any,
    diagnostic: bool,
    selected_steps: list[dict[str, Any]],
    force_id: str | None,
) -> tuple[str, int, list[str], list[str]]:
    command = format_command(step, config)
    input_errors = validate_inputs(root, step, config)
    if input_errors:
        emit(f"[BLOCKED] {step['id']}: missing/invalid inputs: {'; '.join(input_errors)}", log_file)
        return "BLOCKED", 0, [], []

    before = snapshot(root, selected_steps, config)
    backup_root: Path | None = None
    moved: list[tuple[Path, Path]] = []
    if force_id == step["id"]:
        if not force_confirmation(step["id"]):
            emit(f"[BLOCKED] {step['id']}: force confirmation did not match.", log_file)
            return "BLOCKED", 0, [], []
        backup_root, moved = backup_existing(root, step, config)
        emit(f"[FORCE] {step['id']}: backed up {len(moved)} path(s) to {_relative(root, backup_root)}", log_file)

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    diagnostic_path: Path | None = None
    try:
        result = subprocess.run(
            command,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        output = (result.stdout or "") + (result.stderr or "")
    except OSError as exc:
        result = None
        output = f"Could not start command: {exc}\n"
    if diagnostic:
        log_dir = root / "pipeline" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        diagnostic_path = log_dir / f"diag_{step['id']}_{timestamp()}.txt"
        diagnostic_path.write_text(output, encoding="utf-8")
        emit(f"[DIAGNOSTIC-LOG] {_relative(root, diagnostic_path)}", log_file)
    elif output:
        log_file.write(output)
        if not output.endswith("\n"):
            log_file.write("\n")
        log_file.flush()

    exit_code = result.returncode if result is not None else 1
    check = validate_output_contract(root, step, config)
    warning_exit = step["id"] == "C8" and exit_code != 0 and check["all_valid"]
    command_failed = exit_code != 0 and not warning_exit
    output_failed = bool(step.get("outputs")) and not check["all_valid"]

    rollback_errors: list[str] = []
    if backup_root is not None:
        if command_failed or output_failed:
            rollback_errors.extend(
                remove_unbacked_force_outputs(root, step, config, moved)
            )
            rollback_errors.extend(
                restore_force_backup(root, moved, step, config, rollback=True)
            )
            emit(f"[FORCE-ROLLBACK] {step['id']}: restored prior outputs.", log_file)
        else:
            collisions = restore_unowned_from_directory_backups(root, step, config, moved)
            if collisions:
                rollback_errors.extend(collisions)
                emit(
                    f"[OVERWRITE DETECTED] {step['id']}: could not restore sibling paths: {', '.join(collisions)}",
                    log_file,
                )

    after = snapshot(root, selected_steps, config)
    intentional_force_paths = set()
    if force_id == step["id"]:
        intentional_force_paths = {
            _relative(root, path)
            for path in output_files(root, step, config)
            + output_files(root, step, config, "optional_outputs")
        }
    overwritten, undeclared = compare_snapshots(
        before, after, root, step, config, intentional_force_paths
    )
    if rollback_errors:
        overwritten.extend(rollback_errors)
    if overwritten:
        emit(f"[OVERWRITE DETECTED] {step['id']}: {', '.join(overwritten)}", log_file)
    if undeclared:
        emit(f"[UNDECLARED WRITE] {step['id']}: {', '.join(undeclared)}", log_file)
    if rollback_errors:
        emit(f"[FORCE-ROLLBACK-ERROR] {step['id']}: {'; '.join(rollback_errors)}", log_file)

    if command_failed:
        emit(f"[FAILED] {step['id']}: command exit code {exit_code}", log_file)
        status = "FAILED"
    elif output_failed:
        invalid = "; ".join(
            f"{_relative(root, path)}: {reason}" for path, reason in check["invalid"]
        )
        emit(f"[FAILED] {step['id']}: required output validation failed: {invalid}", log_file)
        status = "FAILED"
    elif overwritten or undeclared or rollback_errors:
        status = "FAILED"
    elif warning_exit:
        emit(f"[RAN-WARN] {step['id']}: exit code {exit_code}; required outputs validate.", log_file)
        status = "RAN-WARN"
    else:
        emit(f"[RAN-OK] {step['id']}", log_file)
        status = "RAN-OK"

    if backup_root is not None:
        force_record = write_force_record(
            root, step, backup_root, moved, status, command, rollback_errors
        )
        emit(f"[FORCE-RECORD] {_relative(root, force_record)}", log_file)
    return status, exit_code, overwritten, undeclared


def print_inventory(
    root: Path,
    ordered: list[dict[str, Any]],
    config: dict[str, Any],
    args: argparse.Namespace,
    selected: list[dict[str, Any]],
    selected_ids: set[str],
) -> int:
    states, reasons = all_step_states(
        root, ordered, config, args, selected_ids, args.deep, args.force
    )
    print(f"{'ID':<5} {'KIND':<12} {'STATE':<22} NAME")
    for step in selected:
        state = states[step["id"]]
        print(f"{step['id']:<5} {step['kind']:<12} {state:<22} {step['name']}")
        print(f"      reason: {reasons[step['id']]}")
    print_summary(states[step["id"]] for step in selected)
    return strict_exit(states, (step["id"] for step in selected), args.strict)


def print_summary(statuses: Any) -> None:
    counts: dict[str, int] = {}
    for state in statuses:
        counts[state] = counts.get(state, 0) + 1
    order = (
        "SKIP", "RUN", "RAN-OK", "RAN-WARN", "FAILED", "BLOCKED",
        "BLOCKED-PARTIAL", "BLOCKED-AMBIGUOUS", "BLOCKED-LINK",
        "NOT-TRACKED", "DISABLED", "UNRESOLVED",
    )
    print("SUMMARY: " + " | ".join(f"{state}={counts.get(state, 0)}" for state in order))


def strict_exit(states: dict[str, str], ids: Any, strict: bool) -> int:
    if not strict:
        return 0
    return 1 if any(states.get(step_id, "").startswith("BLOCKED") for step_id in ids) else 0


def run_pipeline(
    root: Path,
    ordered: list[dict[str, Any]],
    config: dict[str, Any],
    args: argparse.Namespace,
    selected: list[dict[str, Any]],
) -> int:
    selected_ids = {step["id"] for step in selected}
    force_step = next((step for step in ordered if step["id"] == args.force), None) if args.force else None
    if args.force and force_step is None:
        raise ValueError(f"Unknown --force step: {args.force}")
    if force_step:
        if force_step["kind"] != "AUTO" or not force_step.get("enabled", True):
            raise ValueError(f"--force refuses {args.force}: only enabled AUTO steps are eligible.")
        if immutable_output(force_step, root, config):
            raise ValueError(f"--force refuses immutable output: {immutable_output(force_step, root, config)}")
        gate_reason = gate_error(force_step, args)
        if gate_reason:
            raise ValueError(f"--force refuses {args.force}: gate is closed ({gate_reason}).")
        if args.force not in selected_ids:
            raise ValueError(f"--force step {args.force} is outside the selected steps.")
        force_destinations = (
            [project_path(root, str(shared), config) for shared in force_step.get("shared_dir", []) or []]
            if force_step["overwrite_behavior"] == "refuse_dir"
            else output_files(root, force_step, config)
            + output_files(root, force_step, config, "optional_outputs")
        )
        for destination in force_destinations:
            link = _link_in_path(destination)
            if link is not None:
                raise ValueError(
                    f"--force refuses link destination {destination}: "
                    f"{link[1]} at {link[0]} -> {link[2]}"
                )

    log_dir = root / "pipeline" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"run_{timestamp()}.log"
    failure = False
    overwrite_detected = False
    status_map, _ = all_step_states(
        root, ordered, config, args, selected_ids, args.deep, args.force
    )
    with log_path.open("w", encoding="utf-8", newline="\n") as log_file:
        emit(f"Pipeline run started: {datetime.now().isoformat(timespec='seconds')}", log_file)
        emit(f"Project root: {root}", log_file)
        for step in selected:
            state, reason = initial_state(
                root, step, config, args, selected_ids, status_map, args.deep, args.force
            )
            for gate_id in step.get("soft_gates", []) or []:
                gate_state = status_map.get(gate_id)
                if gate_state and gate_state.startswith("BLOCKED"):
                    emit(f"[SOFT-GATE] {step['id']}: {gate_id} is {gate_state}; proceeding independently.", log_file)
            if state != "RUN":
                if args.force == step["id"] and state == "SKIP":
                    state = "RUN"
                    reason = "forced rerun requested"
                else:
                    status_map[step["id"]] = state
                    emit(f"[{state}] {step['id']}: {reason}", log_file)
                    continue

            if step["kind"] == "DIAGNOSTIC" and step["id"] == "D0":
                status_map[step["id"]] = "BLOCKED"
                emit("[BLOCKED] D0: CHECK-ONLY; D0 is never run.", log_file)
                continue

            emit(f"[RUN] {step['id']}: {step['name']}", log_file)
            diagnostic = step["kind"] == "DIAGNOSTIC"
            run_status, _, overwritten, undeclared = run_command(
                root, step, config, log_file, diagnostic, selected, args.force
            )
            status_map[step["id"]] = run_status
            if overwritten:
                overwrite_detected = True
            if run_status == "FAILED" or undeclared:
                failure = True

        emit(f"Pipeline run finished: {datetime.now().isoformat(timespec='seconds')}", log_file)
        emit(f"Run log: {_relative(root, log_path)}", log_file)
        emit("FINAL SUMMARY", log_file)
        for state in (
            "SKIP", "RUN", "RAN-OK", "RAN-WARN", "FAILED", "BLOCKED",
            "BLOCKED-PARTIAL", "BLOCKED-AMBIGUOUS", "BLOCKED-LINK",
            "NOT-TRACKED", "DISABLED", "UNRESOLVED",
        ):
            count = sum(1 for step_id in selected_ids if status_map.get(step_id) == state)
            emit(f"  {state}: {count}", log_file)

    print(f"Run log: {_relative(root, log_path)}")
    if overwrite_detected:
        return 3
    if failure:
        return 1
    return strict_exit(status_map, selected_ids, args.strict)


def _escape_md(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _audit_one(
    path: Path,
    deep: bool,
    csv_dialect: dict[str, Any] | None = None,
) -> tuple[str, int | str, str, str]:
    link = _link_in_path(path)
    if not _entry_exists(path):
        return "MISSING", "-", "-", "missing"
    effective = link[3] if link is not None else path
    try:
        info = effective.stat()
    except OSError as exc:
        return "INVALID", "-", "-", f"cannot read target: {exc}"
    via_link = f"; via {link[1]} {link[0]} -> {link[2]}" if link is not None else ""
    modified = datetime.fromtimestamp(info.st_mtime).isoformat(timespec="seconds")
    if stat.S_ISDIR(info.st_mode):
        entries = _walk_entries_no_links(effective)
        files = sum(1 for _, _, kind, _ in entries if kind == "FILE")
        return (
            "DIRECTORY(via-link)" if link is not None else "DIRECTORY",
            files,
            modified,
            "directory (nested links not traversed)" + via_link,
        )
    valid, reason = validate_file(path, deep, csv_dialect)
    return (
        ("VALID(via-link)" if link is not None else "VALID") if valid else "INVALID",
        info.st_size,
        modified,
        reason + via_link,
    )


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _alternate_relative_files(
    root: Path,
    config: dict[str, Any],
    output_entry: dict[str, Any],
    alternate: Any,
) -> list[tuple[str, Path, Path]]:
    original = project_path(root, output_entry["path"], config)
    alternate_value = alternate["path"] if isinstance(alternate, dict) else str(alternate)
    alternate_path = project_path(root, alternate_value, config)
    members = output_entry["members"]
    if members is not None:
        relatives = set(members)
        if _link_in_path(original) is None and _entry_is_dir(original):
            relatives.update(
                item.relative_to(original).as_posix()
                for item, _, kind, _ in _walk_entries_no_links(original)
                if kind == "FILE"
            )
        if _link_in_path(alternate_path) is None and _entry_is_dir(alternate_path):
            relatives.update(
                item.relative_to(alternate_path).as_posix()
                for item, _, kind, _ in _walk_entries_no_links(alternate_path)
                if kind == "FILE"
            )
        return [
            (relative, original / Path(*relative.split("/")), alternate_path / Path(*relative.split("/")))
            for relative in sorted(relatives)
        ]
    return [(original.name, original, alternate_path)]


def audit_project(
    root: Path,
    ordered: list[dict[str, Any]],
    config: dict[str, Any],
    deep: bool,
) -> Path:
    log_dir = root / "pipeline" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    report_path = log_dir / f"audit_{timestamp()}.md"
    lines = [
        "# Pipeline read-only audit",
        "",
        f"- Created: {datetime.now().isoformat(timespec='seconds')}",
        f"- Root: `{root}`",
        f"- Validation: {'deep (all CSV rows parsed)' if deep else 'standard (CSV header checked)'}",
        "- No project step was executed.",
        "",
        "## Declared outputs",
        "",
        "| Step | Path | Exists/validator | Size | Modified | Detail |",
        "|---|---|---:|---:|---|---|",
    ]
    for step in ordered:
        for field in ("outputs", "optional_outputs"):
            for path in output_files(root, step, config, field):
                status, size, modified, detail = _audit_one(
                    path, deep, step.get("csv_dialect")
                )
                if field == "optional_outputs" and status == "MISSING":
                    status = "OPTIONAL-MISSING"
                    detail = "optional output not present"
                lines.append(
                    f"| {step['id']} ({field}) | `{_escape_md(_relative(root, path))}` | "
                    f"{status} | {size} | {modified} | {_escape_md(detail)} |"
                )
    lines.extend(["", "## Alternate output comparisons", ""])
    comparisons: list[tuple[str, str, str, str, str, str]] = []
    for step in ordered:
        alternates = step.get("alternates", []) or []
        if not alternates:
            continue
        entries = output_entries(step)
        for entry in entries:
            if entry["members"] is None:
                continue
            for alternate in alternates:
                for _, original_file, alternate_file in _alternate_relative_files(
                    root, config, entry, alternate
                ):
                    result = ""
                    if _same_link_target(original_file, alternate_file):
                        left_hash = right_hash = "-"
                        result = _same_link_classification(original_file, alternate_file)
                    elif _link_in_path(original_file) is not None or _link_in_path(alternate_file) is not None:
                        left_hash = right_hash = "-"
                        result = "LINK-OTHER-TARGET"
                    else:
                        left_hash = _hash_file(original_file) if _entry_is_file(original_file) else "-"
                        right_hash = _hash_file(alternate_file) if _entry_is_file(alternate_file) else "-"
                    if not result and left_hash == "-" and right_hash == "-":
                        result = "MISSING-BOTH"
                    elif not result and (left_hash == "-" or right_hash == "-"):
                        result = "MISSING-ONE-SIDE"
                    elif not result and left_hash == right_hash:
                        result = "IDENTICAL"
                    elif not result:
                        result = "DIVERGENT"
                    comparisons.append(
                        (
                            step["id"],
                            _relative(root, original_file),
                            _relative(root, alternate_file),
                            left_hash,
                            right_hash,
                            result,
                        )
                    )
    if comparisons:
        lines.extend(
            [
                "| Step | Declared path | Alternate path | Declared SHA-256 | Alternate SHA-256 | Result |",
                "|---|---|---|---|---|---|",
            ]
        )
        for row in comparisons:
            lines.append("| " + " | ".join(f"`{_escape_md(cell)}`" if "/" in cell else _escape_md(cell) for cell in row) + " |")
    else:
        lines.append("No alternate pairs are declared.")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Audit report: {_relative(root, report_path)}")
    return report_path


MANIFEST_FIELDS = ("path", "size", "mtime", "sha256", "type", "target", "details")
DEPENDENCY_DIRECTORY_NAMES = {".venv", "venv", "node_modules"}


def _manifest_rows(root: Path) -> list[dict[str, str]]:
    pipeline_dir = root / "pipeline"
    records: list[dict[str, str]] = []
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            children = list(os.scandir(directory))
        except OSError as exc:
            raise OSError(f"Cannot inventory directory {directory}: {exc}") from exc
        for child in children:
            if child.name == "__pycache__":
                continue
            path = Path(child.path)
            if _normalize_absolute(path) == _normalize_absolute(pipeline_dir):
                continue
            info = _entry_stat(path)
            if info is None:
                continue
            link = _link_entry(path)
            if link is not None:
                records.append({
                    "path": _relative(root, path),
                    "size": str(info.st_size),
                    "mtime": str(info.st_mtime_ns),
                    "sha256": "",
                    "type": link[0],
                    "target": link[1],
                    "details": "",
                })
            elif stat.S_ISDIR(info.st_mode):
                if child.name.casefold() in DEPENDENCY_DIRECTORY_NAMES:
                    entries = _walk_entries_no_links(path)
                    files = [entry for entry in entries if entry[2] == "FILE"]
                    links = [entry for entry in entries if entry[2] != "FILE"]
                    total_size = sum(file_info.st_size for _, file_info, _, _ in files)
                    records.append({
                        "path": _relative(root, path),
                        "size": str(total_size),
                        "mtime": str(info.st_mtime_ns),
                        "sha256": "",
                        "type": "DEPENDENCY-SUMMARY",
                        "target": "",
                        "details": (
                            f"files={len(files)}; total_size_bytes={total_size}; "
                            f"nested_links_not_traversed={len(links)}"
                        ),
                    })
                else:
                    pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                records.append({
                    "path": _relative(root, path),
                    "size": str(info.st_size),
                    "mtime": str(info.st_mtime_ns),
                    "sha256": _hash_file(path),
                    "type": "FILE",
                    "target": "",
                    "details": "",
                })
    return sorted(records, key=lambda row: row["path"])


def write_baseline_manifest(root: Path) -> Path:
    log_dir = root / "pipeline" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    output = log_dir / f"baseline_manifest_{timestamp()}.csv"
    rows = _manifest_rows(root)
    with output.open("w", encoding="utf-8", newline="") as stream:
        stream.write("# scope=project files and links outside pipeline/; links are recorded but never traversed\n")
        stream.write("# excluded=pipeline/ (runner, reports, logs, and baseline files)\n")
        stream.write("# excluded=**/__pycache__/ (generated Python bytecode)\n")
        stream.write("# summarized=.venv/, venv/, node_modules/ (one row each; regular-file count and total bytes, no per-file hashes)\n")
        writer = csv.writer(stream)
        writer.writerow(MANIFEST_FIELDS)
        writer.writerows([[row[field] for field in MANIFEST_FIELDS] for row in rows])
    print(f"Baseline manifest: {_relative(root, output)} ({len(rows)} entries)")
    return output


def verify_baseline_manifest(root: Path, manifest_file: str) -> int:
    manifest_path = Path(manifest_file)
    if not manifest_path.is_absolute():
        manifest_path = root / manifest_path
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as stream:
        first_line = stream.readline()
        while first_line.startswith("#"):
            first_line = stream.readline()
        reader = csv.DictReader(io.StringIO(first_line + stream.read()))
        if reader.fieldnames is None or any(field not in reader.fieldnames for field in MANIFEST_FIELDS):
            raise ValueError(f"Invalid baseline manifest header: {manifest_path}")
        baseline: dict[str, dict[str, str]] = {}
        for row in reader:
            if not row.get("path") or any(row.get(field) is None for field in MANIFEST_FIELDS[1:]):
                raise ValueError(f"Invalid baseline manifest row: {manifest_path}")
            baseline[row["path"]] = {field: row[field] for field in MANIFEST_FIELDS[1:]}
    current = {
        row["path"]: {field: row[field] for field in MANIFEST_FIELDS[1:]}
        for row in _manifest_rows(root)
    }
    new_paths = sorted(current.keys() - baseline.keys())
    missing_paths = sorted(baseline.keys() - current.keys())
    changed_paths = sorted(
        path for path in current.keys() & baseline.keys()
        if current[path] != baseline[path]
    )
    for path in new_paths:
        print(f"[NEW] {path}")
    for path in missing_paths:
        print(f"[MISSING] {path}")
    for path in changed_paths:
        print(f"[CHANGED] {path}")
    print(
        "MANIFEST SUMMARY: "
        f"NEW={len(new_paths)} | MISSING={len(missing_paths)} | CHANGED={len(changed_paths)}"
    )
    return 1 if new_paths or missing_paths or changed_paths else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safe KLTN pipeline runner. Project commands are invoked without a shell."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="List current step states without running steps.")
    mode.add_argument("--dry-run", action="store_true", help="Print the execution plan without running steps.")
    mode.add_argument("--audit", action="store_true", help="Write a read-only output/alternate audit.")
    mode.add_argument("--manifest", action="store_true", help="Write a SHA-256 baseline for files outside pipeline/.")
    mode.add_argument("--verify-manifest", metavar="FILE", help="Read-only comparison against a baseline manifest.")
    parser.add_argument("--only", metavar="ID", help="Select exactly one step.")
    parser.add_argument("--from", dest="from_id", metavar="ID", help="Select a step and all DAG descendants.")
    parser.add_argument("--diagnostics", action="store_true", help="Allow stdout-only diagnostics to run.")
    parser.add_argument("--force", metavar="ID", help="Back up and rerun one eligible AUTO step.")
    parser.add_argument("--confirm-regex-reviewed", action="store_true")
    parser.add_argument("--allow-legacy-inputs", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Return nonzero if any selected step is BLOCKED.")
    parser.add_argument("--deep", action="store_true", help="Parse all CSV rows during validation.")
    parser.add_argument("--root", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.only and args.from_id:
        parser.error("--only and --from cannot be combined.")
    if args.root and os.environ.get("PIPELINE_SELFTEST") != "1":
        parser.error("--root is reserved for pipeline/selftest.py.")
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    try:
        ordered, config, _ = load_project(root)
        selected = select_steps(ordered, args.only, args.from_id)
        selected_ids = {step["id"] for step in selected}
        if args.force and args.only and args.force != args.only:
            parser.error("--force must match --only when --only is supplied.")
        if args.force and args.from_id and args.force not in selected_ids:
            parser.error("--force step must be inside the --from selection.")
        if args.list:
            return print_inventory(root, ordered, config, args, selected, selected_ids)
        if args.audit:
            audit_project(root, ordered, config, args.deep)
            return 0
        if args.manifest:
            write_baseline_manifest(root)
            return 0
        if args.verify_manifest:
            return verify_baseline_manifest(root, args.verify_manifest)
        if args.dry_run:
            states, reasons = all_step_states(
                root, ordered, config, args, selected_ids, args.deep, args.force
            )
            print(f"{'ID':<5} {'STATE':<22} DETAIL")
            for step in selected:
                print(f"{step['id']:<5} {states[step['id']]:<22} {reasons[step['id']]}")
                for gate_id in step.get("soft_gates", []) or []:
                    gate_state = states.get(gate_id)
                    if gate_state and gate_state.startswith("BLOCKED"):
                        print(f"      SOFT-GATE warning: {gate_id} is {gate_state}; this does not block the step.")
            print_summary(states[step["id"]] for step in selected)
            return strict_exit(states, selected_ids, args.strict)
        return run_pipeline(root, ordered, config, args, selected)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
