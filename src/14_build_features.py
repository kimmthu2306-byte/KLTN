#!/usr/bin/env python3
"""Build Chapter 4 features and extend the VCB content-ID lineage globally."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPECTED_ROWS = 754_383
ALLOWED_TIME_SOURCES = {"true", "F1", "F2", "interp", "missing"}
COHORT_ORDER = ("A", "B1", "C")


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def require_columns(frame: pd.DataFrame, columns: set[str], label: str) -> None:
    missing = columns - set(frame.columns)
    if missing:
        raise ValueError(f"{label} is missing columns: {sorted(missing)}")


def normalize_source_text(
    table: pd.DataFrame, root: Path, normalize
) -> pd.Series:
    result = pd.Series("", index=table.index, dtype="object")
    for source_name, indexes in table.groupby("source_file", sort=False).groups.items():
        source_value = Path(str(source_name))
        source_path = (
            source_value.resolve()
            if source_value.is_absolute()
            else (root / source_value).resolve()
        )
        if not source_path.is_file():
            raise FileNotFoundError(f"Extracted source referenced by t3_0 is missing: {source_path}")
        raw = pd.read_csv(
            source_path,
            dtype=str,
            keep_default_na=False,
            encoding="utf-8-sig",
            low_memory=False,
        )
        columns = {str(column).strip().casefold(): column for column in raw.columns}
        text_column = columns.get("transactiondetails")
        if text_column is None:
            raise ValueError(f"{source_path} has no TransactionDetails column.")

        row_numbers = pd.to_numeric(
            table.loc[indexes, "source_row"], errors="raise"
        ).astype("int64")
        if row_numbers.lt(1).any() or row_numbers.gt(len(raw)).any():
            raise ValueError(
                f"{source_path}: source_row is outside 1..{len(raw):,}."
            )
        source_text = raw[text_column].astype(str).fillna("")
        extracted = source_text.iloc[row_numbers.to_numpy() - 1].to_numpy()
        result.loc[indexes] = extracted

    return result.map(normalize)


def compute_shared_norms(
    dev: pd.DataFrame,
    holdout: pd.DataFrame,
    v2_to_norms: dict[str, set[str]],
) -> set[str]:
    dev_ids = set(dev["content_id"].astype(str))
    holdout_ids = set(holdout["content_id"].astype(str))
    missing = (dev_ids | holdout_ids) - set(v2_to_norms)
    if missing:
        raise ValueError(f"Label IDs are absent from v2 crosswalk: {sorted(missing)[:10]}")
    return set().union(*(v2_to_norms[value] for value in dev_ids)) & set().union(
        *(v2_to_norms[value] for value in holdout_ids)
    )


def set_overlap_report(
    dev: pd.DataFrame,
    holdout: pd.DataFrame,
    org: pd.DataFrame,
    v2_to_norms: dict[str, set[str]],
    norm_text,
) -> dict[str, dict[str, int]]:
    frames = {"dev": dev, "holdout": holdout, "org_candidates": org}
    keyed: dict[str, dict[str, set[str]]] = {}
    for name, frame in frames.items():
        ids = set(frame["content_id"].astype(str))
        norms = set().union(*(v2_to_norms[value] for value in ids))
        text_norms = set(frame["text"].astype(str).map(norm_text))
        keyed[name] = {"id_v2": ids, "norm_v1": norms, "norm_text_09": text_norms}

    result = {}
    pairs = (
        ("dev", "holdout"),
        ("dev", "org_candidates"),
        ("holdout", "org_candidates"),
    )
    for left, right in pairs:
        pair_name = f"{left}_vs_{right}"
        result[pair_name] = {
            key: len(keyed[left][key] & keyed[right][key])
            for key in ("id_v2", "norm_v1", "norm_text_09")
        }
    return result


def validate_label_ids(
    frames: list[tuple[str, Path, pd.DataFrame]],
    v2_to_norms: dict[str, set[str]],
    global_id_by_norm: dict[str, int],
    normalize_v2,
    content_id_v2,
) -> tuple[pd.DataFrame, dict[str, dict[str, int]]]:
    rows = []
    summary: dict[str, dict[str, int]] = {}
    for name, path, frame in frames:
        require_columns(frame, {"content_id", "text"}, str(path))
        raw_column = "raw_example" if "raw_example" in frame.columns else "text"
        source_counts = {
            "rows": int(len(frame)),
            "hash_matches": 0,
            "multi_norm_v1": 0,
            "missing_v2_ids": 0,
            "missing_global_norms": 0,
        }
        for record in frame.to_dict("records"):
            v2_id = str(record["content_id"]).strip()
            if not v2_id or v2_id not in v2_to_norms:
                source_counts["missing_v2_ids"] += 1
                linked_norms: set[str] = set()
            else:
                linked_norms = v2_to_norms[v2_id]
            hash_source = str(record.get(raw_column, ""))
            hash_matches = content_id_v2(normalize_v2(hash_source)) == v2_id
            source_counts["hash_matches"] += int(hash_matches)
            multi_norm = len(linked_norms) > 1
            source_counts["multi_norm_v1"] += int(multi_norm)
            missing_global = sorted(norm for norm in linked_norms if norm not in global_id_by_norm)
            source_counts["missing_global_norms"] += len(missing_global)
            rows.append(
                {
                    "label_source": name,
                    "content_id_v2": v2_id,
                    "hash_source_column": raw_column,
                    "v2_hash_matches": hash_matches,
                    "n_norm_v1_per_v2": len(linked_norms),
                    "multi_norm_v1": multi_norm,
                    "all_norm_v1_present_in_global_map": not missing_global,
                    "linked_global_content_ids": "|".join(
                        str(global_id_by_norm[norm])
                        for norm in sorted(linked_norms)
                        if norm in global_id_by_norm
                    ),
                    "linked_content_norms": "|".join(sorted(linked_norms)),
                }
            )
        if source_counts["hash_matches"] != source_counts["rows"]:
            raise ValueError(
                f"{name}: {source_counts['rows'] - source_counts['hash_matches']:,} "
                "v2 IDs do not match their source text hash."
            )
        if source_counts["missing_v2_ids"] or source_counts["missing_global_norms"]:
            raise ValueError(f"{name}: a v2 ID or linked v1 norm is absent from the global map.")
        summary[name] = source_counts
    return pd.DataFrame(rows), summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis-table", required=True)
    parser.add_argument("--row-content-id", required=True)
    parser.add_argument("--vcb-timed", required=True)
    parser.add_argument("--unique-contents", required=True)
    parser.add_argument("--id-map-v1-v2", required=True)
    parser.add_argument("--comparison-table", required=True)
    parser.add_argument("--time-coverage", required=True)
    parser.add_argument("--dev", required=True)
    parser.add_argument("--old-test-template", required=True)
    parser.add_argument("--old-test-filled", required=True)
    parser.add_argument("--org-candidates", required=True)
    parser.add_argument("--org-candidates-filled", required=True)
    parser.add_argument("--settings", default="config/settings.yaml")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    sys.path.insert(0, str(SRC))
    from ch4_common.io import read_csv, sha256_file
    from ch4_common.seeds import load_seed

    legacy = load_module(SRC / "03_unique_contents.py", "ch4_legacy_unique_contents")
    norm_v2_module = load_module(SRC / "norm_v2.py", "ch4_norm_v2")
    holdout_module = load_module(SRC / "09_holdout_eval.py", "ch4_holdout_eval")
    normalize = legacy.normalize
    normalize_v2 = norm_v2_module.normalize_v2
    content_id_v2 = norm_v2_module.content_id_v2
    norm_text = holdout_module.norm_text

    input_paths = {
        "analysis_table": resolve_path(args.analysis_table),
        "row_content_id": resolve_path(args.row_content_id),
        "vcb_timed": resolve_path(args.vcb_timed),
        "unique_contents": resolve_path(args.unique_contents),
        "id_map_v1_v2": resolve_path(args.id_map_v1_v2),
        "comparison_table": resolve_path(args.comparison_table),
        "time_coverage": resolve_path(args.time_coverage),
        "dev": resolve_path(args.dev),
        "old_test_template": resolve_path(args.old_test_template),
        "old_test_filled": resolve_path(args.old_test_filled),
        "org_candidates": resolve_path(args.org_candidates),
        "org_candidates_filled": resolve_path(args.org_candidates_filled),
        "settings": resolve_path(args.settings),
    }
    out = resolve_path(args.out)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite existing output directory: {out}")
    seed = load_seed(input_paths["settings"])

    table = read_csv(input_paths["analysis_table"], dtype=str, keep_default_na=False)
    row_content_id = read_csv(input_paths["row_content_id"], dtype=str, keep_default_na=False)
    vcb_timed = read_csv(input_paths["vcb_timed"], dtype=str, keep_default_na=False)
    unique_v1 = read_csv(input_paths["unique_contents"], dtype=str, keep_default_na=False)
    id_map = read_csv(input_paths["id_map_v1_v2"], dtype=str, keep_default_na=False)
    comparison = read_csv(input_paths["comparison_table"], dtype=str, keep_default_na=False)

    label_frames = [
        ("dev", input_paths["dev"], read_csv(input_paths["dev"], dtype=str, keep_default_na=False)),
        (
            "old_test_template",
            input_paths["old_test_template"],
            read_csv(input_paths["old_test_template"], dtype=str, keep_default_na=False),
        ),
        (
            "old_test_filled",
            input_paths["old_test_filled"],
            read_csv(input_paths["old_test_filled"], dtype=str, keep_default_na=False),
        ),
        (
            "org_candidates",
            input_paths["org_candidates"],
            read_csv(input_paths["org_candidates"], dtype=str, keep_default_na=False),
        ),
        (
            "org_candidates_filled",
            input_paths["org_candidates_filled"],
            read_csv(input_paths["org_candidates_filled"], dtype=str, keep_default_na=False),
        ),
    ]
    label_by_name = {name: frame for name, _, frame in label_frames}

    require_columns(
        table,
        {
            "row_id", "cohort", "bank", "source_file", "source_row", "stt",
            "transaction_date", "event_time", "time_source", "channel", "amount_in",
        },
        "analysis table",
    )
    require_columns(row_content_id, {"row_id", "content_id"}, "row_content_id")
    require_columns(vcb_timed, {"row_id", "time_source", "t_est", "amount"}, "vcb_timed")
    require_columns(unique_v1, {"content_id", "norm", "count", "example"}, "unique_contents")
    require_columns(id_map, {"content_id", "content_id_v2"}, "id_map_v1_v2")
    require_columns(comparison, {"cohort", "incoming_total_vnd"}, "comparison table")
    if len(table) != EXPECTED_ROWS:
        raise ValueError(f"Expected {EXPECTED_ROWS:,} analysis rows, found {len(table):,}.")
    if table["row_id"].duplicated().any():
        raise ValueError("Analysis table row_id values are not unique.")
    if row_content_id["row_id"].duplicated().any():
        raise ValueError("row_content_id contains duplicate row_id values.")

    table["source_row_num"] = pd.to_numeric(table["source_row"], errors="raise").astype("int64")
    raw_text = normalize_source_text(table, ROOT, normalize)
    table["content_norm"] = raw_text
    table.drop(columns=["source_row_num"], inplace=True)

    base_unique = unique_v1[["content_id", "norm", "count", "example"]].copy()
    base_unique["content_id"] = pd.to_numeric(base_unique["content_id"], errors="raise").astype("int64")
    base_unique["count"] = pd.to_numeric(base_unique["count"], errors="raise").astype("int64")
    base_unique["norm"] = base_unique["norm"].astype(str)
    if base_unique["content_id"].duplicated().any() or base_unique["norm"].duplicated().any():
        raise ValueError("unique_contents must have unique content_id and norm values.")
    empty_base = base_unique.loc[base_unique["norm"].eq("")]
    if len(empty_base) != 1 or int(empty_base["content_id"].iloc[0]) != 0:
        raise ValueError("Expected the existing empty-normalization VCB ID to be 0.")
    if int(empty_base["count"].iloc[0]) != 3_305:
        raise ValueError("The VCB empty-normalization count changed from the audited 3,305.")

    base_norm_to_id = dict(zip(base_unique["norm"], base_unique["content_id"]))
    source_id_map = row_content_id.copy()
    source_id_map["content_id"] = pd.to_numeric(
        source_id_map["content_id"], errors="raise"
    ).astype("int64")
    if len(source_id_map) != int(table["cohort"].eq("A").sum()):
        raise ValueError("row_content_id does not cover exactly all cohort A rows.")

    vcb = table.loc[table["cohort"].eq("A"), ["row_id", "content_norm"]].merge(
        source_id_map, on="row_id", how="outer", validate="one_to_one", indicator=True
    )
    if not vcb["_merge"].eq("both").all():
        raise ValueError("VCB row IDs and row_content_id.csv do not match exactly.")
    vcb["base_norm"] = vcb["content_id"].map(
        base_unique.set_index("content_id")["norm"]
    )
    if vcb["base_norm"].isna().any() or vcb["base_norm"].astype(str).ne(
        vcb["content_norm"].astype(str)
    ).any():
        raise ValueError("A VCB row's existing content_id does not match its v1 content_norm.")
    observed_vcb_counts = vcb.groupby("content_id").size().sort_index()
    declared_vcb_counts = base_unique.set_index("content_id")["count"].sort_index()
    if not observed_vcb_counts.equals(declared_vcb_counts):
        raise ValueError("VCB row counts by content_id do not match unique_contents.csv.")

    if not vcb_timed["row_id"].is_unique:
        raise ValueError("vcb_timed.csv row_id values are not unique.")
    vcb_check = table.loc[table["cohort"].eq("A"), ["row_id", "time_source", "event_time"]].merge(
        vcb_timed[["row_id", "time_source", "t_est"]],
        on="row_id",
        how="outer",
        suffixes=("_analysis", "_timed"),
        validate="one_to_one",
        indicator=True,
    )
    if not vcb_check["_merge"].eq("both").all():
        raise ValueError("VCB row IDs in t3_0 and vcb_timed.csv do not match exactly.")
    if vcb_check["time_source_analysis"].astype(str).ne(
        vcb_check["time_source_timed"].astype(str)
    ).any():
        raise ValueError("VCB time_source differs between t3_0 and vcb_timed.csv.")
    vcb_check["analysis_time"] = pd.to_datetime(vcb_check["event_time"], errors="coerce")
    vcb_check["timed_time"] = pd.to_datetime(vcb_check["t_est"], errors="coerce")
    if not vcb_check["analysis_time"].eq(vcb_check["timed_time"]).all():
        raise ValueError("VCB event_time differs from vcb_timed.csv t_est.")

    base_norms = set(base_norm_to_id)
    table_norms = set(table["content_norm"].astype(str))
    if not base_norms.issubset(table_norms):
        raise ValueError("The analysis table does not contain every existing VCB norm.")
    new_norms = sorted(table_norms - base_norms)
    next_id = max(base_norm_to_id.values()) + 1
    global_id_by_norm = dict(base_norm_to_id)
    for offset, norm in enumerate(new_norms):
        global_id_by_norm[norm] = next_id + offset
    table["content_id"] = table["content_norm"].map(global_id_by_norm).astype("int64")
    table["content_empty"] = table["content_norm"].eq("")

    raw_time_source = table["time_source"].astype(str)
    table["time_source_raw"] = raw_time_source
    table["time_source"] = raw_time_source.replace({"observed": "true"})
    unexpected_sources = sorted(set(table["time_source"]) - ALLOWED_TIME_SOURCES)
    if unexpected_sources:
        raise ValueError(f"Unexpected time_source values: {unexpected_sources}")
    table["time_truth_available"] = table["time_source"].isin({"true", "F1", "F2"})
    if table["time_source"].eq("true").sum() != 162_702:
        raise ValueError("Expected observed→true mapping for 63,735 B1 and 98,967 C rows.")
    if table["time_source"].eq("missing").sum() != 167:
        raise ValueError("Expected to retain 167 B1 rows with missing source time.")

    dev = label_by_name["dev"]
    holdout = label_by_name["old_test_filled"]
    org = label_by_name["org_candidates"]
    old_v1_norm_by_id = dict(zip(base_unique["content_id"].astype(str), base_unique["norm"]))
    v2_to_norms: dict[str, set[str]] = defaultdict(set)
    for v1_id, v2_id in id_map[["content_id", "content_id_v2"]].drop_duplicates().itertuples(
        index=False, name=None
    ):
        if str(v1_id) not in old_v1_norm_by_id:
            raise ValueError(f"v1 content_id {v1_id} from id_map has no unique_contents norm.")
        v2_to_norms[str(v2_id)].add(old_v1_norm_by_id[str(v1_id)])

    shared_norms = compute_shared_norms(dev, holdout, v2_to_norms)
    if len(shared_norms) != 4:
        raise ValueError(f"Expected the four documented shared norms, found {len(shared_norms)}.")
    overlap_counts = set_overlap_report(dev, holdout, org, v2_to_norms, norm_text)
    expected_dev_holdout = {
        "id_v2": 0,
        "norm_v1": 4,
        "norm_text_09": 0,
    }
    if overlap_counts["dev_vs_holdout"] != expected_dev_holdout:
        raise ValueError(
            "Dev/holdout overlap changed from the accepted result: "
            f"{overlap_counts['dev_vs_holdout']}"
        )
    for name in ("dev_vs_org_candidates", "holdout_vs_org_candidates"):
        if any(overlap_counts[name].values()):
            raise ValueError(f"Unexpected overlap with org candidates: {name}={overlap_counts[name]}")

    pair_rows = id_map[["content_id", "content_id_v2"]].drop_duplicates().copy()
    pair_rows["content_id"] = pair_rows["content_id"].astype(str)
    pair_rows["content_id_v2"] = pair_rows["content_id_v2"].astype(str)
    pair_rows["content_norm"] = pair_rows["content_id"].map(old_v1_norm_by_id)
    if pair_rows["content_norm"].isna().any():
        raise ValueError("A v2/v1 crosswalk row has no original v1 norm.")
    pair_rows["global_content_id_v1"] = pair_rows["content_norm"].map(global_id_by_norm)
    if pair_rows["global_content_id_v1"].isna().any():
        raise ValueError("A v2/v1 crosswalk norm is absent from the global ID map.")
    n_norm_per_v2 = pair_rows.groupby("content_id_v2")["content_norm"].transform("nunique")
    n_v2_per_norm = pair_rows.groupby("content_norm")["content_id_v2"].transform("nunique")
    pair_rows["n_norm_v1_per_v2"] = n_norm_per_v2.astype("int64")
    pair_rows["n_v2_per_norm_v1"] = n_v2_per_norm.astype("int64")
    pair_rows["multi_norm_v1"] = pair_rows["n_norm_v1_per_v2"].gt(1)
    pair_rows["shared_dev_holdout"] = pair_rows["content_norm"].isin(shared_norms)
    crosswalk = pair_rows[
        [
            "content_id_v2",
            "global_content_id_v1",
            "content_norm",
            "n_norm_v1_per_v2",
            "n_v2_per_norm_v1",
            "multi_norm_v1",
            "shared_dev_holdout",
        ]
    ].sort_values(["content_id_v2", "global_content_id_v1"], kind="stable")
    if crosswalk.duplicated(["content_id_v2", "global_content_id_v1"]).any():
        raise ValueError("The v2/v1 crosswalk has duplicate ID pairs.")

    validation, label_validation_summary = validate_label_ids(
        label_frames,
        v2_to_norms,
        global_id_by_norm,
        normalize_v2,
        content_id_v2,
    )
    for source_name, _, frame in label_frames:
        if frame["content_id"].astype(str).isin(
            set(validation.loc[validation["label_source"].eq(source_name), "content_id_v2"])
        ).sum() != len(frame):
            raise ValueError(f"Not all IDs were validated in {source_name}.")

    table["shared_dev_holdout"] = table["content_norm"].isin(shared_norms)
    amount = pd.to_numeric(table["amount_in"].replace("", pd.NA), errors="coerce").astype("Int64")
    table["amount"] = amount
    table["amount_is_zero"] = amount.eq(0).fillna(False)
    table["stt"] = pd.to_numeric(table["stt"].replace("", pd.NA), errors="coerce").astype("Int64")
    table["transaction_date"] = pd.to_datetime(
        table["transaction_date"], errors="coerce"
    ).dt.strftime("%Y-%m-%d").fillna("")
    table["t_est"] = pd.to_datetime(table["event_time"], errors="coerce").dt.strftime(
        "%Y-%m-%d %H:%M:%S"
    ).fillna("")
    table["channel"] = table["channel"].fillna("").astype(str)

    features = table[
        [
            "row_id",
            "cohort",
            "bank",
            "stt",
            "transaction_date",
            "t_est",
            "time_source",
            "time_source_raw",
            "time_truth_available",
            "channel",
            "amount",
            "amount_is_zero",
            "content_id",
            "content_norm",
            "content_empty",
            "shared_dev_holdout",
        ]
    ].copy()
    if len(features) != EXPECTED_ROWS:
        raise AssertionError(f"Feature row count changed: {len(features):,}.")
    if features["row_id"].duplicated().any():
        raise AssertionError("features.row_id is not unique.")
    if features["content_id"].isna().any() or features["content_id"].astype(str).str.strip().eq("").any():
        raise AssertionError("features contains an empty content_id.")
    if features.loc[features["content_empty"], "content_id"].ne(0).any():
        raise AssertionError("Empty content_norm rows must use reserved global ID 0.")
    if features.loc[features["content_empty"], "content_norm"].ne("").any():
        raise AssertionError("content_empty flag disagrees with content_norm.")

    cohort_norm_sets = {
        cohort: set(features.loc[features["cohort"].eq(cohort), "content_norm"])
        for cohort in COHORT_ORDER
    }
    shared_cohort_norms = {
        norm: [cohort for cohort in COHORT_ORDER if norm in cohort_norm_sets[cohort]]
        for norm in set.union(*cohort_norm_sets.values())
    }
    multi_cohort_norms = {
        norm: groups for norm, groups in shared_cohort_norms.items() if len(groups) > 1
    }
    new_norms_b1 = cohort_norm_sets["B1"] - cohort_norm_sets["A"]
    new_norms_c = cohort_norm_sets["C"] - cohort_norm_sets["A"] - cohort_norm_sets["B1"]
    empty_rows_by_cohort = (
        features.loc[features["content_empty"]].groupby("cohort").size().astype(int).to_dict()
    )

    incoming_by_cohort = (
        features.groupby("cohort", sort=False)["amount"].sum(min_count=1).fillna(0).astype("int64")
    )
    expected_incoming = (
        comparison.assign(
            incoming_total_vnd=pd.to_numeric(
                comparison["incoming_total_vnd"], errors="raise"
            ).round().astype("int64")
        )
        .groupby("cohort")["incoming_total_vnd"]
        .sum()
    )
    for cohort in COHORT_ORDER:
        actual = int(incoming_by_cohort.get(cohort, 0))
        expected = int(expected_incoming.get(cohort, 0))
        if actual != expected:
            raise ValueError(
                f"Incoming total mismatch for {cohort}: features={actual}, t3_6={expected}."
            )
    zero_a = int(features.loc[features["cohort"].eq("A"), "amount"].eq(0).sum())
    if zero_a != 19:
        raise ValueError(f"Expected 19 zero-incoming cohort A rows, found {zero_a}.")

    time_coverage = read_csv(
        input_paths["time_coverage"], dtype=str, keep_default_na=False
    )
    require_columns(time_coverage, {"cohort", "time_source", "rows"}, "time coverage table")
    expected_coverage = (
        time_coverage.loc[time_coverage["cohort"].eq("A")]
        .assign(rows=lambda frame: pd.to_numeric(frame["rows"], errors="raise"))
        .groupby("time_source")["rows"]
        .sum()
        .astype("int64")
        .sort_index()
    )
    actual_coverage = (
        features.loc[features["cohort"].eq("A")]
        .groupby("time_source_raw")
        .size()
        .astype("int64")
        .sort_index()
    )
    if not actual_coverage.equals(expected_coverage):
        raise ValueError(
            "VCB source counts do not match t3_2_time_coverage.csv: "
            f"features={actual_coverage.to_dict()}, table={expected_coverage.to_dict()}."
        )

    cohort_counts = features.groupby("cohort", sort=False).size().astype(int).to_dict()
    counts_by_cohort_source = (
        features.groupby(["cohort", "time_source"], sort=True)
        .size()
        .astype(int)
        .to_dict()
    )
    id_norm_pairs = pd.DataFrame(
        {
            "content_id": list(global_id_by_norm.values()),
            "content_norm": list(global_id_by_norm.keys()),
        }
    )
    counts = (
        features.groupby(["content_norm", "cohort"], sort=False)
        .size()
        .unstack(fill_value=0)
        .reindex(columns=COHORT_ORDER, fill_value=0)
        .rename(columns={"A": "count_A", "B1": "count_B1", "C": "count_C"})
    )
    counts.insert(0, "count", counts.sum(axis=1))
    examples = raw_text.groupby(table["content_norm"], sort=False).first()
    counts["example"] = examples.reindex(counts.index).fillna("")
    global_unique = id_norm_pairs.merge(
        counts.reset_index(),
        on="content_norm",
        how="left",
        validate="one_to_one",
    )
    global_unique["content_empty"] = global_unique["content_norm"].eq("")
    global_unique["shared_dev_holdout"] = global_unique["content_norm"].isin(shared_norms)
    global_unique = global_unique[
        [
            "content_id",
            "content_norm",
            "count",
            "count_A",
            "count_B1",
            "count_C",
            "example",
            "content_empty",
            "shared_dev_holdout",
        ]
    ].sort_values("content_id", kind="stable")
    if global_unique["content_id"].duplicated().any() or global_unique["content_norm"].duplicated().any():
        raise ValueError("Global unique-content table is not one-to-one.")
    empty_global = global_unique.loc[global_unique["content_empty"]]
    if len(empty_global) != 1 or int(empty_global["content_id"].iloc[0]) != 0:
        raise ValueError("Reserved empty-content ID changed from 0.")
    if global_unique["count"].sum() != EXPECTED_ROWS:
        raise AssertionError("Global unique counts do not sum to the feature row count.")

    row_content_global = features[
        ["row_id", "cohort", "content_id", "content_norm", "content_empty", "shared_dev_holdout"]
    ].copy()
    original_pairs = row_content_id[["row_id", "content_id"]].copy()
    original_pairs["content_id"] = pd.to_numeric(
        original_pairs["content_id"], errors="raise"
    ).astype("int64")
    expanded_vcb = row_content_global.loc[row_content_global["cohort"].eq("A"), [
        "row_id", "content_id"
    ]]
    exact_vcb = original_pairs.merge(
        expanded_vcb,
        on=["row_id", "content_id"],
        how="outer",
        indicator=True,
        validate="one_to_one",
    )
    if not exact_vcb["_merge"].eq("both").all():
        raise AssertionError("Expanded mapping changed an existing VCB row_id/content_id pair.")

    outputs = {
        "features": out / "features.csv",
        "row_content_id_global": out / "row_content_id_global.csv",
        "unique_contents_global": out / "unique_contents_global.csv",
        "crosswalk": out / "id_v2_to_global_v1_crosswalk.csv",
        "label_validation": out / "hand_label_id_validation.csv",
        "metadata": out / "run_metadata.json",
    }
    output_parent = out.parent
    output_parent.mkdir(parents=True, exist_ok=True)
    out.mkdir()
    features.to_csv(outputs["features"], index=False, encoding="utf-8-sig")
    row_content_global.to_csv(
        outputs["row_content_id_global"], index=False, encoding="utf-8-sig"
    )
    global_unique.to_csv(
        outputs["unique_contents_global"], index=False, encoding="utf-8-sig"
    )
    crosswalk.to_csv(outputs["crosswalk"], index=False, encoding="utf-8-sig")
    validation.to_csv(outputs["label_validation"], index=False, encoding="utf-8-sig")

    referenced_sources = sorted(
        {
            (ROOT / str(value)).resolve()
            if not Path(str(value)).is_absolute()
            else Path(str(value)).resolve()
            for value in table["source_file"].unique()
        }
    )
    all_inputs = sorted(
        set(input_paths.values())
        | set(referenced_sources)
        | {
            SRC / "03_unique_contents.py",
            SRC / "norm_v2.py",
            SRC / "09_holdout_eval.py",
            SRC / "features" / "assign_time.py",
            SRC / "14_build_features.py",
            SRC / "ch4_common" / "io.py",
            SRC / "ch4_common" / "seeds.py",
        }
    )
    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "parameters": vars(args),
        "seed": seed,
        "python_version": sys.version.split()[0],
        "library_versions": {
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "pyyaml": yaml.__version__,
        },
        "row_count": len(features),
        "cohort_rows": cohort_counts,
        "time_source_counts_by_cohort": {
            f"{cohort}|{source}": count
            for (cohort, source), count in counts_by_cohort_source.items()
        },
        "time_source_mapping": {
            "observed_to_true": ["B1", "C"],
            "time_source_raw_column": "time_source_raw",
            "time_truth_available_true": ["true", "F1", "F2"],
            "time_truth_available_false": ["interp", "missing"],
            "missing_time_policy": "retain row; do not interpolate",
        },
        "global_content_id_policy": {
            "normalizer": "normalize() from src/03_unique_contents.py",
            "preserve_vcb_ids": True,
            "new_ids_order": "lexicographic content_norm, starting max existing ID + 1",
            "empty_content_norm_reserved_id": 0,
            "content_empty_rows_by_cohort": empty_rows_by_cohort,
            "new_norm_ids_first_seen_in_B1": len(new_norms_b1),
            "new_norm_ids_first_seen_in_C_after_A_and_B1": len(new_norms_c),
            "norms_shared_by_two_or_more_cohorts": len(multi_cohort_norms),
            "shared_norms_by_cohort_count": {
                str(number): sum(len(cohorts) == number for cohorts in multi_cohort_norms.values())
                for number in (2, 3)
            },
            "shared_dev_holdout_norm_count": len(shared_norms),
            "label_id_validation": label_validation_summary,
        },
        "leakage_check": overlap_counts,
        "zero_incoming_cohort_A_rows": zero_a,
        "incoming_vnd_by_cohort": {
            cohort: int(incoming_by_cohort.get(cohort, 0)) for cohort in COHORT_ORDER
        },
        "sha256_inputs": {
            str(path): sha256_file(path) for path in all_inputs if path.is_file()
        },
    }
    outputs["metadata"].write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("Rows by cohort:", cohort_counts)
    print("Time source by cohort:", metadata["time_source_counts_by_cohort"])
    print("New content IDs:", {"B1": len(new_norms_b1), "C": len(new_norms_c)})
    print("Shared norms across cohorts:", len(multi_cohort_norms))
    print("Empty content rows:", empty_rows_by_cohort)
    print("Incoming totals:", metadata["incoming_vnd_by_cohort"])
    print(f"Output: {out}")


if __name__ == "__main__":
    main()
