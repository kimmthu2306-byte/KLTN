#!/usr/bin/env python3
"""Estimate B1 interpolation error under VCB-shaped missing-time masks."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RATES = (0.3209, 0.3931)
RATE_LABELS = ("32.09%", "39.31%")
MASK_METHODS = ("vcb_run_blocks", "random_rows")
FILTER_MODES = ("filter_on", "filter_off")
METHOD_LABELS = {
    "vcb_run_blocks": "Đoạn theo VCB",
    "random_rows": "Ngẫu nhiên từng dòng",
}
FILTER_LABELS = {"filter_on": "lọc 300 giây", "filter_off": "không lọc"}
DENSITY_EDGES = (1, 2, 5, 10, 25, 50, 100, 250, 500, 1000, np.inf)
DENSITY_LABELS = (
    "1",
    "2-4",
    "5-9",
    "10-24",
    "25-49",
    "50-99",
    "100-249",
    "250-499",
    "500-999",
    "1000+",
)


@dataclass(frozen=True)
class InterpolationResult:
    estimate_seconds: np.ndarray
    rejected_anchor_indices: np.ndarray
    trusted_anchor_indices: np.ndarray
    edge_clamped_mask: np.ndarray
    uninterpolatable_mask: np.ndarray
    prior_fallback_candidate_count: int


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def require_columns(frame: pd.DataFrame, columns: set[str], label: str) -> None:
    missing = columns - set(frame.columns)
    if missing:
        raise ValueError(f"{label} is missing columns: {sorted(missing)}")


def parse_truth_column(values: pd.Series) -> pd.Series:
    normalized = values.astype(str).str.strip().str.lower()
    invalid = ~normalized.isin({"true", "false"})
    if invalid.any():
        raise ValueError(
            "time_truth_available contains values other than true/false: "
            f"{sorted(normalized.loc[invalid].unique())}"
        )
    return normalized.eq("true")


def source_family(row_id: str) -> str:
    parts = str(row_id).split("|")
    if len(parts) < 3 or parts[0] != "B1":
        raise ValueError(f"Cannot identify B1 source file from row_id: {row_id}")
    family = re.sub(r"_parsed_\d+\.csv$", "", parts[1])
    if family == parts[1]:
        raise ValueError(f"Unexpected B1 source-file name in row_id: {row_id}")
    return family


def load_assign_time_primitives(path: Path) -> tuple[int, int, Any]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    selected: list[ast.stmt] = []
    wanted = {"WIN", "OUT_THR", "F1", "F2", "H12"}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = {
                target.id for target in node.targets if isinstance(target, ast.Name)
            }
            if names & wanted:
                selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == "rmed":
            selected.append(node)
    namespace: dict[str, Any] = {"np": np, "pd": pd, "re": re}
    module = ast.Module(body=selected, type_ignores=[])
    exec(compile(module, str(path), "exec"), namespace)
    missing = wanted - set(namespace)
    if missing or not callable(namespace.get("rmed")):
        raise ValueError(
            f"Could not load assign_time primitives; missing {sorted(missing)}."
        )
    if namespace["WIN"] != 51 or namespace["OUT_THR"] != 300:
        raise ValueError(
            "assign_time.py parameters changed: expected WIN=51 and OUT_THR=300, "
            f"received WIN={namespace['WIN']} and OUT_THR={namespace['OUT_THR']}."
        )
    return int(namespace["WIN"]), int(namespace["OUT_THR"]), namespace["rmed"]


def format_number(value: object, decimals: int = 3) -> str:
    if value is None or pd.isna(value):
        return "—"
    if isinstance(value, (bool, np.bool_)):
        return "có" if value else "không"
    if isinstance(value, (int, np.integer)):
        return f"{int(value):,}".replace(",", ".")
    if isinstance(value, (float, np.floating)):
        if not np.isfinite(value):
            return "—"
        return (
            f"{float(value):,.{decimals}f}"
            .replace(",", "_")
            .replace(".", ",")
            .replace("_", ".")
        )
    return str(value).replace("|", r"\|")


def dataframe_markdown(frame: pd.DataFrame) -> str:
    if frame.empty:
        return "_Không có dòng._"
    headers = [str(column) for column in frame.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in frame.itertuples(index=False, name=None):
        lines.append("| " + " | ".join(format_number(value) for value in row) + " |")
    return "\n".join(lines)


def density_label(count: int) -> str:
    for upper, label in zip(DENSITY_EDGES[1:], DENSITY_LABELS):
        if count < upper:
            return label
    return DENSITY_LABELS[-1]


def run_length_label(length: int) -> str:
    if length <= 1:
        return "1"
    if length == 2:
        return "2"
    if length <= 4:
        return "3-4"
    if length <= 8:
        return "5-8"
    if length <= 16:
        return "9-16"
    if length <= 32:
        return "17-32"
    return "33+"


def per_row_mask_run_lengths(mask: np.ndarray, stt: np.ndarray) -> np.ndarray:
    lengths = np.zeros(len(mask), dtype=np.int64)
    start: int | None = None
    for index, value in enumerate(mask):
        contiguous = index > 0 and stt[index] == stt[index - 1] + 1
        if not value or (start is not None and not contiguous):
            if start is not None:
                lengths[start:index] = index - start
            start = None
        if value and start is None:
            start = index
    if start is not None:
        lengths[start:] = len(mask) - start
    return lengths


def make_random_mask(
    n_rows: int, n_mask: int, rng: np.random.Generator
) -> np.ndarray:
    mask = np.zeros(n_rows, dtype=bool)
    if n_mask:
        mask[rng.choice(n_rows, size=n_mask, replace=False)] = True
    return mask


def allocate_mask_counts(
    segment_lengths: list[int], rate: float
) -> tuple[list[int], int]:
    capacities = [max(length - 1, 0) for length in segment_lengths]
    requested = int(round(sum(segment_lengths) * rate))
    target = min(requested, sum(capacities))
    exact = [length * rate for length in segment_lengths]
    allocated = [
        min(int(np.floor(value)), capacity)
        for value, capacity in zip(exact, capacities)
    ]
    remaining = target - sum(allocated)
    order = sorted(
        range(len(segment_lengths)),
        key=lambda index: (exact[index] - np.floor(exact[index]), capacities[index]),
        reverse=True,
    )
    while remaining:
        progressed = False
        for index in order:
            if allocated[index] < capacities[index]:
                allocated[index] += 1
                remaining -= 1
                progressed = True
                if remaining == 0:
                    break
        if not progressed:
            break
    return allocated, requested - sum(allocated)


def make_structured_mask(
    stt: np.ndarray,
    n_mask: int,
    run_length_pool: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, int]:
    mask = np.zeros(len(stt), dtype=bool)
    if n_mask == 0:
        return mask, 0
    attempts = 0
    fallback_rows = 0
    target = min(n_mask, max(len(stt) - 1, 0))
    max_attempts = max(1000, target * 100)
    masked_count = 0
    while masked_count < target and attempts < max_attempts:
        attempts += 1
        start = int(rng.integers(0, len(stt)))
        if mask[start]:
            continue
        requested = int(rng.choice(run_length_pool))
        take = min(requested, target - masked_count)
        end = start
        while end < len(stt) and end - start < take:
            if mask[end] or (
                end > start and stt[end] != stt[end - 1] + 1
            ):
                break
            end += 1
        if end > start:
            mask[start:end] = True
            masked_count += end - start
    remaining = target - masked_count
    if remaining:
        available = np.flatnonzero(~mask)
        chosen = rng.choice(available, size=remaining, replace=False)
        mask[chosen] = True
        fallback_rows = int(remaining)
    return mask, fallback_rows


def make_masks_for_source(
    segments: list[dict[str, Any]],
    rate: float,
    method: str,
    run_length_pool: np.ndarray,
    rng: np.random.Generator,
) -> tuple[list[np.ndarray], int]:
    counts, unmasked_shortfall = allocate_mask_counts(
        [len(segment["stt"]) for segment in segments], rate
    )
    masks: list[np.ndarray] = []
    fallback_rows = unmasked_shortfall
    for segment, n_mask in zip(segments, counts):
        if method == "random_rows":
            masks.append(make_random_mask(len(segment["stt"]), n_mask, rng))
        else:
            mask, fallback = make_structured_mask(
                segment["stt"], n_mask, run_length_pool, rng
            )
            masks.append(mask)
            fallback_rows += fallback
    return masks, fallback_rows


def interpolate_like_assign_time(
    stt: np.ndarray,
    true_seconds: np.ndarray,
    mask: np.ndarray,
    rmed: Any,
    outlier_threshold: int,
    apply_outlier_filter: bool,
) -> InterpolationResult:
    observed = np.flatnonzero(~mask)
    observed_times = true_seconds[observed]
    if apply_outlier_filter:
        observed_deviation = observed_times - rmed(observed_times)
        keep = np.abs(observed_deviation) <= outlier_threshold
    else:
        keep = np.ones(len(observed), dtype=bool)
    trusted = observed[keep]
    rejected = observed[~keep]
    estimate = np.full(len(stt), np.nan, dtype=float)
    edge_clamped = np.zeros(len(stt), dtype=bool)
    uninterpolatable = np.zeros(len(stt), dtype=bool)
    prior_fallback_candidate_count = int(
        apply_outlier_filter and len(observed) > 0 and not keep.any()
    )
    if not len(trusted):
        uninterpolatable[:] = True
        return InterpolationResult(
            estimate,
            rejected,
            trusted,
            edge_clamped,
            uninterpolatable,
            prior_fallback_candidate_count,
        )

    estimate[trusted] = true_seconds[trusted]
    imputed = np.ones(len(stt), dtype=bool)
    imputed[trusted] = False
    interpolated = np.interp(
        stt, stt[trusted], rmed(true_seconds[trusted])
    )
    estimate[imputed] = interpolated[imputed]
    edge_clamped[imputed] = (
        (stt[imputed] < stt[trusted[0]])
        | (stt[imputed] > stt[trusted[-1]])
    )
    return InterpolationResult(
        estimate,
        rejected,
        trusted,
        edge_clamped,
        uninterpolatable,
        prior_fallback_candidate_count,
    )


def build_source_streams(
    features: pd.DataFrame,
    origin: pd.Timestamp,
    gap_hours: float,
    seconds_between: Any,
) -> tuple[list[dict[str, Any]], int]:
    b1 = features.loc[features["cohort"].eq("B1")].copy()
    if b1.empty:
        raise ValueError("features contains no cohort B1 rows.")
    b1["truth"] = parse_truth_column(b1["time_truth_available"])
    b1["stt_num"] = pd.to_numeric(b1["stt"], errors="coerce")
    if b1["stt_num"].isna().any():
        raise ValueError("B1 contains a missing or invalid STT.")
    b1["source_family"] = b1["row_id"].map(source_family)
    sources: list[dict[str, Any]] = []
    gap_count = 0
    for (bank, family), frame in b1.groupby(
        ["bank", "source_family"], sort=True
    ):
        ordered = frame.sort_values("stt_num", kind="stable")
        if ordered["stt_num"].duplicated().any():
            raise ValueError(f"Duplicate STT in B1 source {family}.")
        truth = ordered.loc[ordered["truth"]].copy()
        truth["timestamp"] = pd.to_datetime(truth["t_est"], errors="coerce")
        if truth.empty or truth["timestamp"].isna().any():
            raise ValueError(f"B1 source {family} has no parseable true-time rows.")
        if len(truth) > 1:
            left = truth["timestamp"].iloc[1:].reset_index(drop=True)
            right = truth["timestamp"].iloc[:-1].reset_index(drop=True)
            gap_seconds = seconds_between(left, right).to_numpy(dtype=float)
            breaks = np.flatnonzero(gap_seconds > gap_hours * 3600) + 1
        else:
            breaks = np.asarray([], dtype=np.int64)
        starts = np.concatenate(([0], breaks))
        ends = np.concatenate((breaks, [len(truth)]))
        segments: list[dict[str, Any]] = []
        for segment_index, (start, end) in enumerate(zip(starts, ends), start=1):
            part = truth.iloc[int(start) : int(end)]
            seconds = seconds_between(part["timestamp"], origin).to_numpy(dtype=float)
            segments.append(
                {
                    "label": f"{bank}:{family}:segment_{segment_index:02d}",
                    "stt": part["stt_num"].to_numpy(dtype=np.int64),
                    "row_ids": part["row_id"].to_numpy(dtype=str),
                    "seconds": seconds,
                    "timestamp": part["timestamp"].to_numpy(dtype="datetime64[ns]"),
                    "n_rows": len(part),
                }
            )
        gap_count += len(breaks)
        all_seconds = seconds_between(truth["timestamp"], origin).to_numpy(dtype=float)
        sources.append(
            {
                "bank": str(bank),
                "family": str(family),
                "label": f"{bank}:{family}",
                "segments": segments,
                "stt": truth["stt_num"].to_numpy(dtype=np.int64),
                "seconds": all_seconds,
                "timestamp": truth["timestamp"].to_numpy(dtype="datetime64[ns]"),
                "n_rows": len(truth),
                "gap_splits": len(breaks),
            }
        )
    if len(sources) != 6:
        raise ValueError(f"Expected 6 B1 logical source streams, found {len(sources)}.")
    return sources, gap_count


def load_jitter_residuals(
    path: Path, rmed: Any, origin: pd.Timestamp, seconds_between: Any
) -> tuple[np.ndarray, dict[str, int]]:
    raw = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    require_columns(raw, {"t_exact", "channel", "flag"}, "vcb_timed")
    raw["exact"] = pd.to_datetime(raw["t_exact"], errors="coerce")
    anchors = raw.loc[
        raw["exact"].notna() & raw["channel"].isin({"F1", "F2"})
    ].copy()
    if anchors.empty:
        raise ValueError("vcb_timed contains no F1/F2 exact-time anchors.")
    seconds = seconds_between(anchors["exact"], origin).to_numpy(dtype=float)
    residual = seconds - rmed(seconds)
    trusted = anchors["flag"].fillna("").astype(str).eq("").to_numpy()
    if not trusted.any():
        raise ValueError("No trusted VCB F1/F2 anchors are available for jitter.")
    counts = {
        "all_f1_f2": int(len(anchors)),
        "trusted_f1_f2": int(trusted.sum()),
        "excluded_flagged": int((~trusted).sum()),
    }
    return residual[trusted], counts


def make_density_profiles(
    features: pd.DataFrame,
    sources: list[dict[str, Any]],
    vcb_series: pd.DataFrame,
) -> tuple[
    dict[str, dict[pd.Timestamp, int]],
    list[dict[str, Any]],
    dict[str, float],
]:
    density_by_segment: dict[str, dict[pd.Timestamp, int]] = {}
    require_columns(vcb_series, {"bin_start", "count"}, "VCB main 1-minute series")
    vcb_bins = pd.to_datetime(vcb_series["bin_start"], errors="coerce")
    vcb_count_values = pd.to_numeric(vcb_series["count"], errors="raise")
    if vcb_bins.isna().any() or vcb_bins.duplicated().any():
        raise ValueError("VCB main 1-minute series has invalid or duplicate bins.")
    if (vcb_count_values < 0).any():
        raise ValueError("VCB main 1-minute series contains negative counts.")
    vcb_count_values = vcb_count_values.to_numpy(dtype=np.int64)
    if int(vcb_count_values.sum()) != int(features["cohort"].eq("A").sum()):
        raise ValueError(
            "VCB main 1-minute series count does not equal the VCB feature-row total."
        )
    vcb_row_counts: dict[str, int] = defaultdict(int)
    vcb_minute_counts: dict[str, int] = defaultdict(int)
    for count in vcb_count_values:
        if count:
            band = density_label(int(count))
            vcb_row_counts[band] += int(count)
            vcb_minute_counts[band] += 1
    b1_count_maps: list[dict[pd.Timestamp, int]] = []
    for source in sources:
        for segment in source["segments"]:
            minute_times = pd.Series(pd.to_datetime(segment["timestamp"])).dt.floor("min")
            counts = minute_times.value_counts().to_dict()
            normalized = {pd.Timestamp(minute): int(count) for minute, count in counts.items()}
            density_by_segment[segment["label"]] = normalized
            b1_count_maps.append(normalized)
    rows: list[dict[str, Any]] = []
    b1_row_counts: dict[str, int] = defaultdict(int)
    b1_minute_counts: dict[str, int] = defaultdict(int)
    for counts in b1_count_maps:
        for count in counts.values():
            band = density_label(int(count))
            b1_row_counts[band] += int(count)
            b1_minute_counts[band] += 1
    for label, row_counts, minute_counts in (
        ("VCB", vcb_row_counts, vcb_minute_counts),
        ("B1", b1_row_counts, b1_minute_counts),
    ):
        total_rows = sum(row_counts.values())
        for band in DENSITY_LABELS:
            rows.append(
                {
                    "data_group": label,
                    "density_band_rows_per_minute": band,
                    "rows": row_counts[band],
                    "occupied_stream_minutes": minute_counts[band],
                    "share_rows_pct": (
                        row_counts[band] / total_rows * 100 if total_rows else 0
                    ),
                }
            )
    vcb_row_shares = {
        band: vcb_row_counts[band] / sum(vcb_row_counts.values())
        for band in DENSITY_LABELS
    }
    return density_by_segment, rows, vcb_row_shares


def make_seed(
    root_seed: int,
    rate_index: int,
    method_index: int,
    repetition: int,
    source_index: int,
    purpose: int,
) -> np.random.SeedSequence:
    return np.random.SeedSequence(
        [root_seed, rate_index, method_index, repetition, source_index, purpose]
    )


def make_axis(
    timestamps: np.ndarray,
    frequency_seconds: int,
    origin: pd.Timestamp,
    seconds_between: Any,
) -> tuple[np.ndarray, np.ndarray]:
    seconds = seconds_between(pd.Series(pd.to_datetime(timestamps)), origin).to_numpy(
        dtype=float
    )
    start = int(np.floor(seconds.min() / frequency_seconds) * frequency_seconds)
    end = int(np.floor(seconds.max() / frequency_seconds) * frequency_seconds)
    axis = np.arange(start, end + frequency_seconds, frequency_seconds, dtype=np.int64)
    indices = np.floor(seconds / frequency_seconds).astype(np.int64) - start // frequency_seconds
    counts = np.bincount(indices, minlength=len(axis)).astype(np.uint32)
    if (indices < 0).any() or (indices >= len(axis)).any():
        raise AssertionError("True timestamps fell outside their count-series axis.")
    return axis, counts


def pad_axis(
    axis: tuple[np.ndarray, np.ndarray], frequency_seconds: int, padding_seconds: int
) -> tuple[np.ndarray, np.ndarray]:
    starts, counts = axis
    start = int(
        np.floor((starts[0] - padding_seconds) / frequency_seconds)
        * frequency_seconds
    )
    end = int(
        np.floor((starts[-1] + padding_seconds) / frequency_seconds)
        * frequency_seconds
    )
    padded_starts = np.arange(
        start, end + frequency_seconds, frequency_seconds, dtype=np.int64
    )
    offset = (starts[0] - start) // frequency_seconds
    padded_counts = np.zeros(len(padded_starts), dtype=np.uint32)
    padded_counts[offset : offset + len(counts)] = counts
    return padded_starts, padded_counts


def predicted_counts(
    seconds: np.ndarray, axis_seconds: np.ndarray, frequency_seconds: int
) -> np.ndarray:
    start = int(axis_seconds[0])
    indices = np.floor(seconds / frequency_seconds).astype(np.int64) - start // frequency_seconds
    if (indices < 0).any() or (indices >= len(axis_seconds)).any():
        raise AssertionError("Interpolated timestamps fell outside the true series axis.")
    return np.bincount(indices, minlength=len(axis_seconds)).astype(np.uint32)


def count_metrics(
    true_counts: np.ndarray, estimate_counts: np.ndarray
) -> tuple[float, float, float]:
    difference = np.abs(
        estimate_counts.astype(np.float64) - true_counts.astype(np.float64)
    )
    occupied = true_counts > 0
    relative = difference[occupied] / true_counts[occupied]
    correlation = (
        float(np.corrcoef(true_counts, estimate_counts)[0, 1])
        if np.std(true_counts) > 0 and np.std(estimate_counts) > 0
        else float("nan")
    )
    return (
        float(difference.mean()),
        float(np.median(relative)) if len(relative) else float("nan"),
        correlation,
    )


def error_quantiles(values: np.ndarray) -> tuple[float, float, float]:
    if not len(values):
        return float("nan"), float("nan"), float("nan")
    absolute = np.abs(values)
    return (
        float(np.median(absolute)),
        float(np.quantile(absolute, 0.95)),
        float(np.max(absolute)),
    )


def context_quantiles(
    errors: np.ndarray, labels: np.ndarray
) -> dict[str, tuple[int, float, float, float]]:
    result: dict[str, tuple[int, float, float, float]] = {}
    for label in np.unique(labels):
        selected = errors[labels == label]
        result[str(label)] = (int(len(selected)), *error_quantiles(selected))
    return result


def zero_mask_checks(
    sources: list[dict[str, Any]],
    rmed: Any,
    outlier_threshold: int,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    checks: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    for filter_mode in FILTER_MODES:
        apply_filter = filter_mode == "filter_on"
        for source in sources:
            n_rows = rejected_count = changed_count = prior_fallback_candidates = 0
            for segment in source["segments"]:
                mask = np.zeros(len(segment["stt"]), dtype=bool)
                result = interpolate_like_assign_time(
                    segment["stt"],
                    segment["seconds"],
                    mask,
                    rmed,
                    outlier_threshold,
                    apply_filter,
                )
                n_rows += len(mask)
                rejected_count += len(result.rejected_anchor_indices)
                prior_fallback_candidates += result.prior_fallback_candidate_count
                changed_count += int(
                    np.count_nonzero(
                        result.estimate_seconds != segment["seconds"]
                    )
                )
                if filter_mode == "filter_on":
                    status = (
                        "no_anchors"
                        if not len(result.trusted_anchor_indices)
                        else "one_anchor_edge_only"
                        if len(result.trusted_anchor_indices) == 1
                        else "multiple_anchors"
                    )
                    segments.append(
                        {
                            "source_stream": source["label"],
                            "segment": segment["label"],
                            "rows": len(segment["stt"]),
                            "stt_start": int(segment["stt"].min()),
                            "stt_end": int(segment["stt"].max()),
                            "observed_anchors_at_zero_mask": len(segment["stt"]),
                            "filtered_anchors": len(result.rejected_anchor_indices),
                            "trusted_anchors": len(result.trusted_anchor_indices),
                            "legacy_fallback_candidate": (
                                result.prior_fallback_candidate_count > 0
                            ),
                            "actual_rescue_anchors": 0,
                            "zero_mask_status": status,
                            "uninterpolatable_rows": int(
                                result.uninterpolatable_mask.sum()
                            ),
                        }
                    )
            exact = changed_count == 0
            if not apply_filter and (
                changed_count != 0
                or rejected_count != 0
                or prior_fallback_candidates != 0
            ):
                raise AssertionError(
                    f"Zero-mask unfiltered reconstruction failed for {source['label']}."
                )
            checks.append(
                {
                    "filter_mode": filter_mode,
                    "source_stream": source["label"],
                    "truth_rows": n_rows,
                    "anchors_rejected": rejected_count,
                    "prior_fallback_candidate_segments": prior_fallback_candidates,
                    "actual_rescue_anchor_count": 0,
                    "rows_different_from_truth": changed_count,
                    "exact_match": exact,
                }
            )
            rejections.append(
                {
                    "stage": "zero_mask_after_gap_split",
                    "filter_mode": filter_mode,
                    "mask_rate_pct": 0.0,
                    "mask_method": "none",
                    "source_stream": source["label"],
                    "truth_rows": n_rows,
                    "rejected_median_per_rep": rejected_count,
                    "rejected_p95_per_rep": rejected_count,
                    "rejected_max_per_rep": rejected_count,
                    "rejected_pct": rejected_count / n_rows * 100 if n_rows else 0.0,
                    "prior_fallback_candidate_count": prior_fallback_candidates,
                    "actual_rescue_anchor_count": 0,
                }
            )
    return pd.DataFrame(checks), pd.DataFrame(rejections), pd.DataFrame(segments)


def unsplit_rejection_profile(
    sources: list[dict[str, Any]], rmed: Any, outlier_threshold: int
) -> pd.DataFrame:
    rows = []
    for source in sources:
        deviation = source["seconds"] - rmed(source["seconds"])
        rejected = int(np.count_nonzero(np.abs(deviation) > outlier_threshold))
        rows.append(
            {
                "stage": "unsplit_diagnostic",
                "filter_mode": "filter_on",
                "mask_rate_pct": 0.0,
                "mask_method": "none",
                "source_stream": source["label"],
                "truth_rows": source["n_rows"],
                "rejected_median_per_rep": rejected,
                "rejected_p95_per_rep": rejected,
                "rejected_max_per_rep": rejected,
                "rejected_pct": rejected / source["n_rows"] * 100,
                "prior_fallback_candidate_count": 0,
                "actual_rescue_anchor_count": 0,
            }
        )
    return pd.DataFrame(rows)


def run_scenario(
    *,
    sources: list[dict[str, Any]],
    rate_index: int,
    method_index: int,
    filter_mode: str,
    repetitions: int,
    root_seed: int,
    run_length_pool: np.ndarray,
    rmed: Any,
    outlier_threshold: int,
    jitter_residuals: np.ndarray | None,
    density_by_segment: dict[str, dict[pd.Timestamp, int]],
    vcb_row_shares: dict[str, float],
    b1_density_bands: set[str],
    axis_1m: tuple[np.ndarray, np.ndarray],
    axis_5m: tuple[np.ndarray, np.ndarray],
    min_segment: int,
) -> dict[str, Any]:
    rate = RATES[rate_index]
    method = MASK_METHODS[method_index]
    apply_filter = filter_mode == "filter_on"
    count_1m = np.zeros((repetitions, len(axis_1m[0])), dtype=np.uint32)
    count_5m = np.zeros((repetitions, len(axis_5m[0])), dtype=np.uint32)
    mask_seeds = np.zeros((repetitions, len(sources)), dtype=np.uint64)
    segment_total = sum(len(source["segments"]) for source in sources)
    jitter_seeds = np.zeros((repetitions, segment_total), dtype=np.uint64)
    segment_offsets: list[tuple[int, int]] = []
    offset = 0
    for source in sources:
        segment_offsets.append((offset, offset + len(source["segments"])))
        offset += len(source["segments"])
    stats: dict[
        tuple[str, str, str], list[tuple[int, float, float, float]]
    ] = defaultdict(list)
    count_stats: dict[tuple[str, str], list[tuple[float, float, float]]] = defaultdict(list)
    bin_stats: dict[tuple[str, str], list[tuple[int, int, int, int]]] = defaultdict(list)
    density_bin_stats: dict[
        tuple[str, str, str], list[tuple[int, int, int, int, int, int]]
    ] = defaultdict(list)
    density_time_stats: dict[
        tuple[str, str], list[tuple[int, float, float, float]]
    ] = defaultdict(list)
    reject_by_source = np.zeros((repetitions, len(sources)), dtype=np.int64)
    prior_fallback_by_source = np.zeros((repetitions, len(sources)), dtype=np.int64)
    fallback_total = 0
    requested_masks: list[int] = []
    actual_masks: list[int] = []
    mask_rows_by_rep = np.zeros(repetitions, dtype=np.int64)
    noninterpolatable_all = np.zeros(repetitions, dtype=np.int64)
    noninterpolatable_masked = np.zeros(repetitions, dtype=np.int64)
    edge_clamped_all = np.zeros(repetitions, dtype=np.int64)
    edge_clamped_masked = np.zeros(repetitions, dtype=np.int64)
    segment_accumulator: dict[str, dict[str, int]] = {
        segment["label"]: defaultdict(int)
        for source in sources
        for segment in source["segments"]
    }
    segment_iteration_rows: list[dict[str, Any]] = []
    max_case: dict[str, Any] | None = None
    max_abs_error = -1.0

    for repetition in range(repetitions):
        estimated_parts: list[np.ndarray] = []
        true_parts: list[np.ndarray] = []
        mask_parts: list[np.ndarray] = []
        density_parts: list[np.ndarray] = []
        hour_parts: list[np.ndarray] = []
        run_parts: list[np.ndarray] = []
        segment_size_parts: list[np.ndarray] = []
        edge_parts: list[np.ndarray] = []
        unassigned_parts: list[np.ndarray] = []
        for source_index, source in enumerate(sources):
            mask_state = make_seed(
                root_seed, rate_index, method_index, repetition, source_index, 0
            )
            mask_seeds[repetition, source_index] = mask_state.generate_state(
                1, dtype=np.uint64
            )[0]
            masks, fallback = make_masks_for_source(
                source["segments"],
                rate,
                method,
                run_length_pool,
                np.random.default_rng(mask_state),
            )
            fallback_total += fallback
            requested_masks.append(int(round(source["n_rows"] * rate)))
            source_mask_count = sum(int(mask.sum()) for mask in masks)
            actual_masks.append(source_mask_count)
            mask_rows_by_rep[repetition] += source_mask_count
            for segment_index, (segment, mask) in enumerate(
                zip(source["segments"], masks)
            ):
                simulated_seconds = segment["seconds"]
                jitter_seed_index = segment_offsets[source_index][0] + segment_index
                jitter_state = make_seed(
                    root_seed,
                    rate_index,
                    method_index,
                    repetition,
                    source_index,
                    segment_index + 1,
                )
                jitter_seeds[repetition, jitter_seed_index] = jitter_state.generate_state(
                    1, dtype=np.uint64
                )[0]
                if jitter_residuals is not None:
                    jitter_rng = np.random.default_rng(jitter_state)
                    simulated_seconds = simulated_seconds + jitter_rng.choice(
                        jitter_residuals, size=len(simulated_seconds), replace=True
                    )
                result = interpolate_like_assign_time(
                    segment["stt"],
                    simulated_seconds,
                    mask,
                    rmed,
                    outlier_threshold,
                    apply_filter,
                )
                estimated = result.estimate_seconds
                reject_by_source[repetition, source_index] += len(
                    result.rejected_anchor_indices
                )
                prior_fallback_by_source[repetition, source_index] += (
                    result.prior_fallback_candidate_count
                )
                unassigned = result.uninterpolatable_mask
                finite_estimate = np.isfinite(estimated)
                edge_clamped = result.edge_clamped_mask
                noninterpolatable_all[repetition] += int(unassigned.sum())
                noninterpolatable_masked[repetition] += int(
                    (unassigned & mask).sum()
                )
                edge_clamped_all[repetition] += int(edge_clamped.sum())
                edge_clamped_masked[repetition] += int(
                    (edge_clamped & mask).sum()
                )
                status = segment_accumulator[segment["label"]]
                status["no_anchor_repetitions"] += int(
                    len(result.trusted_anchor_indices) == 0
                )
                status["one_anchor_repetitions"] += int(
                    len(result.trusted_anchor_indices) == 1
                )
                status["uninterpolatable_rows_total"] += int(unassigned.sum())
                status["uninterpolatable_masked_rows_total"] += int(
                    (unassigned & mask).sum()
                )
                status["edge_clamped_rows_total"] += int(edge_clamped.sum())
                status["edge_clamped_masked_rows_total"] += int(
                    (edge_clamped & mask).sum()
                )
                status["rejected_anchor_total"] += len(
                    result.rejected_anchor_indices
                )
                status["legacy_fallback_candidate_total"] += (
                    result.prior_fallback_candidate_count
                )
                segment_iteration_rows.append(
                    {
                        "repetition": repetition + 1,
                        "source_stream": source["label"],
                        "segment": segment["label"],
                        "rows": len(segment["stt"]),
                        "masked_rows": int(mask.sum()),
                        "observed_anchors_before_filter": int((~mask).sum()),
                        "filtered_anchor_count": len(
                            result.rejected_anchor_indices
                        ),
                        "trusted_anchor_count": len(
                            result.trusted_anchor_indices
                        ),
                        "anchor_status": (
                            "no_anchors"
                            if not len(result.trusted_anchor_indices)
                            else "one_anchor_edge_only"
                            if len(result.trusted_anchor_indices) == 1
                            else "multiple_anchors"
                        ),
                        "uninterpolatable_rows": int(unassigned.sum()),
                        "edge_clamped_rows": int(edge_clamped.sum()),
                        "edge_clamped_masked_rows": int(
                            (edge_clamped & mask).sum()
                        ),
                        "legacy_fallback_candidate": (
                            result.prior_fallback_candidate_count > 0
                        ),
                    }
                )
                if mask.any() and not finite_estimate[mask].all():
                    # The time-error summaries exclude these rows; bin errors retain them.
                    pass
                for index in np.flatnonzero(mask & finite_estimate):
                    error = float(estimated[index] - segment["seconds"][index])
                    absolute_error = abs(error)
                    if absolute_error > max_abs_error:
                        trusted = result.trusted_anchor_indices
                        left_candidates = trusted[
                            segment["stt"][trusted] < segment["stt"][index]
                        ]
                        right_candidates = trusted[
                            segment["stt"][trusted] > segment["stt"][index]
                        ]
                        left_index = (
                            int(left_candidates[-1]) if len(left_candidates) else None
                        )
                        right_index = (
                            int(right_candidates[0]) if len(right_candidates) else None
                        )
                        max_case = {
                            "iteration": repetition + 1,
                            "source_stream": source["label"],
                            "segment": segment["label"],
                            "row_id": str(segment["row_ids"][index]),
                            "stt": int(segment["stt"][index]),
                            "true_time": str(pd.Timestamp(segment["timestamp"][index])),
                            "estimated_time": str(
                                pd.Timestamp(segment["timestamp"][index])
                                + pd.to_timedelta(
                                    estimated[index] - segment["seconds"][index],
                                    unit="s",
                                )
                            ),
                            "signed_error_seconds": error,
                            "absolute_error_seconds": absolute_error,
                            "classification": (
                                "edge_clamped"
                                if edge_clamped[index]
                                else "interior_interpolation"
                            ),
                            "trusted_anchor_count": len(trusted),
                            "rejected_anchor_count": len(
                                result.rejected_anchor_indices
                            ),
                            "legacy_fallback_candidate": (
                                result.prior_fallback_candidate_count > 0
                            ),
                            "left_anchor_stt": (
                                int(segment["stt"][left_index])
                                if left_index is not None
                                else None
                            ),
                            "right_anchor_stt": (
                                int(segment["stt"][right_index])
                                if right_index is not None
                                else None
                            ),
                            "cross_segment_anchors_used": 0,
                        }
                        max_abs_error = absolute_error
                estimated_parts.append(estimated)
                true_parts.append(segment["seconds"])
                mask_parts.append(mask)
                edge_parts.append(edge_clamped)
                unassigned_parts.append(unassigned)
                segment_size_parts.append(
                    np.full(len(mask), len(mask), dtype=np.int64)
                )
                minute_times = pd.to_datetime(segment["timestamp"]).floor("min")
                density_map = density_by_segment[segment["label"]]
                density_labels = np.asarray(
                    [density_label(density_map[pd.Timestamp(t)]) for t in minute_times],
                    dtype=str,
                )
                density_parts.append(density_labels)
                hour_parts.append(np.asarray([t.hour for t in minute_times], dtype=int))
                row_runs = per_row_mask_run_lengths(mask, segment["stt"])
                run_parts.append(
                    np.asarray([run_length_label(int(value)) for value in row_runs], dtype=str)
                )

        estimated_all = np.concatenate(estimated_parts)
        true_all = np.concatenate(true_parts)
        mask_all = np.concatenate(mask_parts)
        density_all = np.concatenate(density_parts)
        hour_all = np.concatenate(hour_parts)
        run_all = np.concatenate(run_parts)
        segment_sizes = np.concatenate(segment_size_parts)
        edge_all = np.concatenate(edge_parts)
        finite_all = np.isfinite(estimated_all)
        bin_vectors: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        for label, seconds in (("1min", 60), ("5min", 300)):
            true_bin = np.floor(true_all / seconds).astype(np.int64)
            estimate_bin = np.full(len(true_all), np.iinfo(np.int64).min)
            estimate_bin[finite_all] = np.floor(
                estimated_all[finite_all] / seconds
            ).astype(np.int64)
            bin_vectors[label] = (
                true_bin,
                estimate_bin,
                ~finite_all | (true_bin != estimate_bin),
            )
        finite_all = np.isfinite(estimated_all)
        scopes = {
            "all_segments": np.ones(len(true_all), dtype=bool),
            "segments_ge_min": segment_sizes >= min_segment,
        }

        for scope_name, scope_mask in scopes.items():
            masked_assigned = mask_all & scope_mask & finite_all
            errors = estimated_all[masked_assigned] - true_all[masked_assigned]
            for context_type, context_value, context_mask in (
                ("all", "all", np.ones(len(errors), dtype=bool)),
                ("interior", "interior", ~edge_all[masked_assigned]),
                ("edge_clamped", "edge_clamped", edge_all[masked_assigned]),
            ):
                selected_errors = errors[context_mask]
                stats[(scope_name, context_type, context_value)].append(
                    (len(selected_errors), *error_quantiles(selected_errors))
                )
            labels_by_context = (
                ("density", density_all[masked_assigned]),
                ("hour", hour_all[masked_assigned].astype(str)),
                ("run_length", run_all[masked_assigned]),
            )
            for context_type, labels in labels_by_context:
                for value in np.unique(labels):
                    selected_errors = errors[labels == value]
                    stats[(scope_name, context_type, str(value))].append(
                        (len(selected_errors), *error_quantiles(selected_errors))
                    )
                    if context_type == "density":
                        density_time_stats[(scope_name, str(value))].append(
                            (len(selected_errors), *error_quantiles(selected_errors))
                        )
            for band in DENSITY_LABELS:
                density_selected = (
                    mask_all & scope_mask & (density_all == band)
                )
                density_all_selected = scope_mask & (density_all == band)
                for frequency in ("1min", "5min"):
                    wrong = density_selected & bin_vectors[frequency][2]
                    wrong_all = density_all_selected & bin_vectors[frequency][2]
                    density_bin_stats[(scope_name, frequency, band)].append(
                        (
                            int(wrong.sum()),
                            int(density_selected.sum()),
                            int((density_selected & finite_all).sum()),
                            int(wrong_all.sum()),
                            int(density_all_selected.sum()),
                            int((density_all_selected & finite_all).sum()),
                        )
                    )

        for label, axis, output, frequency in (
            ("1min", axis_1m, count_1m, 60),
            ("5min", axis_5m, count_5m, 300),
        ):
            starts, true_counts = axis
            estimate_counts = predicted_counts(
                estimated_all[finite_all], starts, frequency
            )
            output[repetition] = estimate_counts
            wrong_rows = bin_vectors[label][2]
            for scope_name, scope_mask in scopes.items():
                scoped_counts = true_counts.copy()
                scoped_estimates = predicted_counts(
                    estimated_all[scope_mask & finite_all], starts, frequency
                )
                if not scope_mask.all():
                    scoped_counts = np.bincount(
                        np.floor(true_all[scope_mask] / frequency).astype(np.int64)
                        - int(starts[0]) // frequency,
                        minlength=len(starts),
                    ).astype(np.uint32)
                count_stats[(scope_name, label)].append(
                    count_metrics(scoped_counts, scoped_estimates)
                )
                masked_scope = mask_all & scope_mask
                bin_stats[(scope_name, label)].append(
                    (
                        int((wrong_rows & masked_scope).sum()),
                        int(masked_scope.sum()),
                        int((wrong_rows & scope_mask).sum()),
                        int(scope_mask.sum()),
                    )
                )

    time_rows: list[dict[str, Any]] = []
    for (scope_name, context_type, context_value), values in sorted(stats.items()):
        array = np.asarray(values, dtype=float)
        finite_stats = array[np.isfinite(array[:, 1])]
        time_rows.append(
            {
                "segment_scope": scope_name,
                "mask_rate_pct": rate * 100,
                "mask_method": method,
                "filter_mode": filter_mode,
                "context_type": context_type,
                "context_value": context_value,
                "n_assigned_masked_rows_total": int(array[:, 0].sum()),
                "median_abs_error_seconds_median_rep": (
                    float(np.nanmedian(array[:, 1]))
                    if len(finite_stats)
                    else float("nan")
                ),
                "p95_abs_error_seconds_median_rep": (
                    float(np.nanmedian(array[:, 2]))
                    if len(finite_stats)
                    else float("nan")
                ),
                "max_abs_error_seconds_max_rep": (
                    float(np.nanmax(array[:, 3]))
                    if len(finite_stats)
                    else float("nan")
                ),
            }
        )

    bin_rows: list[dict[str, Any]] = []
    for (scope_name, frequency), values in sorted(count_stats.items()):
        array = np.asarray(values, dtype=float)
        wrong_masked = sum(item[0] for item in bin_stats[(scope_name, frequency)])
        total_masked = sum(item[1] for item in bin_stats[(scope_name, frequency)])
        wrong_all = sum(item[2] for item in bin_stats[(scope_name, frequency)])
        total_all = sum(item[3] for item in bin_stats[(scope_name, frequency)])
        bin_rows.append(
            {
                "segment_scope": scope_name,
                "mask_rate_pct": rate * 100,
                "mask_method": method,
                "filter_mode": filter_mode,
                "frequency": frequency,
                "wrong_bin_masked_rows_total": int(wrong_masked),
                "masked_rows_total": int(total_masked),
                "wrong_bin_masked_pct": (
                    wrong_masked / total_masked * 100 if total_masked else 0.0
                ),
                "wrong_bin_all_rows_total": int(wrong_all),
                "all_rows_total": int(total_all),
                "wrong_bin_all_pct": (
                    wrong_all / total_all * 100 if total_all else 0.0
                ),
                "count_mae_median_rep": float(np.nanmedian(array[:, 0])),
                "median_relative_count_error_median_rep_pct": float(
                    np.nanmedian(array[:, 1]) * 100
                ),
                "count_correlation_median_rep": float(np.nanmedian(array[:, 2])),
            }
        )

    density_rows: list[dict[str, Any]] = []
    reweighted_rows: list[dict[str, Any]] = []
    for scope_name in ("all_segments", "segments_ge_min"):
        available_bands = [
            band for band in DENSITY_LABELS if band in b1_density_bands
        ]
        covered_share = sum(vcb_row_shares.get(band, 0.0) for band in available_bands)
        estimated_mask_bands = [
            band
            for band in available_bands
            if sum(
                sample[1]
                for sample in density_bin_stats[(scope_name, "5min", band)]
            )
            > 0
        ]
        estimated_all_bands = [
            band
            for band in available_bands
            if sum(
                sample[4]
                for sample in density_bin_stats[(scope_name, "5min", band)]
            )
            > 0
        ]
        estimated_mask_coverage = sum(
            vcb_row_shares.get(band, 0.0) for band in estimated_mask_bands
        )
        estimated_all_coverage = sum(
            vcb_row_shares.get(band, 0.0) for band in estimated_all_bands
        )
        weighted_wrong_masked_rate = (
            0.0
            if estimated_mask_bands == available_bands
            else float("nan")
        )
        weighted_wrong_all_rate = (
            0.0
            if estimated_all_bands == available_bands
            else float("nan")
        )
        for band in DENSITY_LABELS:
            row: dict[str, Any] = {
                "segment_scope": scope_name,
                "density_band_rows_per_minute": band,
                "vcb_row_share_pct": vcb_row_shares.get(band, 0.0) * 100,
                "b1_band_covered": band in available_bands,
            }
            for frequency in ("1min", "5min"):
                samples = density_bin_stats[(scope_name, frequency, band)]
                wrong = sum(sample[0] for sample in samples)
                total = sum(sample[1] for sample in samples)
                assigned = sum(sample[2] for sample in samples)
                wrong_all = sum(sample[3] for sample in samples)
                total_all = sum(sample[4] for sample in samples)
                assigned_all = sum(sample[5] for sample in samples)
                time_samples = density_time_stats.get((scope_name, band), [])
                if time_samples:
                    time_array = np.asarray(time_samples, dtype=float)
                    median_error = float(np.nanmedian(time_array[:, 1]))
                    p95_error = float(np.nanmedian(time_array[:, 2]))
                else:
                    median_error = p95_error = float("nan")
                row[f"{frequency}_wrong_bin_rows"] = int(wrong)
                row[f"{frequency}_masked_rows"] = int(total)
                row[f"{frequency}_wrong_bin_pct"] = (
                    wrong / total * 100 if total else float("nan")
                )
                row[f"{frequency}_assigned_rows"] = int(assigned)
                row[f"{frequency}_wrong_bin_all_rows"] = int(wrong_all)
                row[f"{frequency}_all_rows"] = int(total_all)
                row[f"{frequency}_wrong_bin_all_pct"] = (
                    wrong_all / total_all * 100 if total_all else float("nan")
                )
                row[f"{frequency}_assigned_all_rows"] = int(assigned_all)
                row[f"{frequency}_median_abs_error_seconds"] = median_error
                row[f"{frequency}_p95_abs_error_seconds"] = p95_error
                if (
                    frequency == "5min"
                    and total
                    and band in estimated_mask_bands
                    and np.isfinite(weighted_wrong_masked_rate)
                ):
                    weighted_wrong_masked_rate += (
                        vcb_row_shares.get(band, 0.0)
                        / estimated_mask_coverage
                        * wrong
                        / total
                    )
                if (
                    frequency == "5min"
                    and total_all
                    and band in estimated_all_bands
                    and np.isfinite(weighted_wrong_all_rate)
                ):
                    weighted_wrong_all_rate += (
                        vcb_row_shares.get(band, 0.0)
                        / estimated_all_coverage
                        * wrong_all
                        / total_all
                    )
            density_rows.append(row)
        reweighted_rows.append(
            {
                "segment_scope": scope_name,
                "frequency": "5min",
                "vcb_density_coverage_pct": covered_share * 100,
                "vcb_density_uncovered_pct": max(0.0, 1.0 - covered_share) * 100,
                "vcb_density_masked_estimated_coverage_pct": (
                    estimated_mask_coverage * 100
                ),
                "vcb_density_all_rows_estimated_coverage_pct": (
                    estimated_all_coverage * 100
                ),
                "conditional_vcb_weighted_wrong_bin_masked_pct": (
                    weighted_wrong_masked_rate * 100
                    if estimated_mask_coverage
                    and estimated_mask_bands == available_bands
                    else float("nan")
                ),
                "conditional_vcb_weighted_wrong_bin_all_pct": (
                    weighted_wrong_all_rate * 100
                    if estimated_all_coverage
                    and estimated_all_bands == available_bands
                    else float("nan")
                ),
                "weighted_only_over_covered_bands": True,
            }
        )

    rejection_rows: list[dict[str, Any]] = []
    for source_index, source in enumerate(sources):
        values = reject_by_source[:, source_index]
        fallback_values = prior_fallback_by_source[:, source_index]
        rejection_rows.append(
            {
                "stage": "masked_simulation_unmasked_anchor_rejections",
                "filter_mode": filter_mode,
                "mask_rate_pct": rate * 100,
                "mask_method": method,
                "source_stream": source["label"],
                "truth_rows": source["n_rows"],
                "rejected_median_per_rep": float(np.median(values)),
                "rejected_p95_per_rep": float(np.quantile(values, 0.95)),
                "rejected_max_per_rep": int(np.max(values)),
                "rejected_pct_median_rep": (
                    float(np.median(values)) / source["n_rows"] * 100
                ),
                "legacy_fallback_candidate_median_per_rep": float(
                    np.median(fallback_values)
                ),
                "actual_rescue_anchor_count": 0,
            }
        )

    segment_status_rows = []
    for source in sources:
        for segment in source["segments"]:
            values = segment_accumulator[segment["label"]]
            segment_status_rows.append(
                {
                    "source_stream": source["label"],
                    "segment": segment["label"],
                    "rows": len(segment["stt"]),
                    "repetitions": repetitions,
                    "no_anchor_repetitions": values["no_anchor_repetitions"],
                    "no_anchor_pct": (
                        values["no_anchor_repetitions"] / repetitions * 100
                    ),
                    "one_anchor_repetitions": values["one_anchor_repetitions"],
                    "one_anchor_pct": (
                        values["one_anchor_repetitions"] / repetitions * 100
                    ),
                    "uninterpolatable_rows_per_rep_mean": (
                        values["uninterpolatable_rows_total"]
                        / repetitions
                    ),
                    "uninterpolatable_masked_rows_per_rep_mean": (
                        values["uninterpolatable_masked_rows_total"]
                        / repetitions
                    ),
                    "edge_clamped_rows_per_rep_mean": (
                        values["edge_clamped_rows_total"] / repetitions
                    ),
                    "edge_clamped_masked_rows_per_rep_mean": (
                        values["edge_clamped_masked_rows_total"] / repetitions
                    ),
                    "rejected_anchors_per_rep_mean": (
                        values["rejected_anchor_total"] / repetitions
                    ),
                    "legacy_fallback_candidate_count": (
                        values["legacy_fallback_candidate_total"]
                    ),
                }
            )

    noninterpolatable_rows = [
        {
            "scope": "all_rows",
            "rows_per_rep_mean": float(noninterpolatable_all.mean()),
            "rows_per_rep_max": int(noninterpolatable_all.max()),
            "rate_pct_per_rep_mean": (
                float(noninterpolatable_all.mean()) / sum(s["n_rows"] for s in sources) * 100
            ),
        },
        {
            "scope": "masked_rows",
            "rows_per_rep_mean": float(noninterpolatable_masked.mean()),
            "rows_per_rep_max": int(noninterpolatable_masked.max()),
            "rate_pct_per_rep_mean": (
                float(noninterpolatable_masked.mean())
                / max(float(mask_rows_by_rep.mean()), 1.0)
                * 100
            ),
        },
        {
            "scope": "edge_clamped_all_rows",
            "rows_per_rep_mean": float(edge_clamped_all.mean()),
            "rows_per_rep_max": int(edge_clamped_all.max()),
            "rate_pct_per_rep_mean": (
                float(edge_clamped_all.mean()) / sum(s["n_rows"] for s in sources) * 100
            ),
        },
        {
            "scope": "edge_clamped_masked_rows",
            "rows_per_rep_mean": float(edge_clamped_masked.mean()),
            "rows_per_rep_max": int(edge_clamped_masked.max()),
            "rate_pct_per_rep_mean": (
                float(edge_clamped_masked.mean())
                / max(float(mask_rows_by_rep.mean()), 1.0)
                * 100
            ),
        },
    ]
    return {
        "mask_rate_pct": rate * 100,
        "mask_method": method,
        "filter_mode": filter_mode,
        "time_rows": time_rows,
        "bin_rows": bin_rows,
        "density_rows": density_rows,
        "reweighted_rows": reweighted_rows,
        "rejection_rows": rejection_rows,
        "segment_status_rows": segment_status_rows,
        "segment_iteration_rows": segment_iteration_rows,
        "noninterpolatable_rows": noninterpolatable_rows,
        "max_case": max_case,
        "noninterpolatable_all": noninterpolatable_all,
        "noninterpolatable_masked": noninterpolatable_masked,
        "edge_clamped_all": edge_clamped_all,
        "edge_clamped_masked": edge_clamped_masked,
        "count_1m": count_1m,
        "count_5m": count_5m,
        "mask_seeds": mask_seeds,
        "jitter_seeds": jitter_seeds,
        "segment_offsets": segment_offsets,
        "mask_fallback_rows_total": int(fallback_total),
        "requested_mask_rows_median": float(np.median(requested_masks)),
        "actual_mask_rows_median": float(np.median(actual_masks)),
    }


def write_npz(
    path: Path,
    scenario: dict[str, Any],
    axis_1m: tuple[np.ndarray, np.ndarray],
    axis_5m: tuple[np.ndarray, np.ndarray],
    origin: pd.Timestamp,
    seed: int,
    mode: str,
    segment_labels: list[str],
) -> None:
    def labels(axis: np.ndarray) -> np.ndarray:
        timestamps = origin + pd.to_timedelta(axis, unit="s")
        return pd.DatetimeIndex(timestamps).strftime("%Y-%m-%dT%H:%M:%S").to_numpy(
            dtype="U19"
        )

    np.savez_compressed(
        path,
        scenario=np.asarray(
            f"{scenario['mask_rate_pct']:.2f}%_{scenario['mask_method']}_{scenario['filter_mode']}"
        ),
        mode=np.asarray(mode),
        seed=np.asarray(seed, dtype=np.uint32),
        source_mask_seeds=scenario["mask_seeds"],
        segment_jitter_seeds=scenario["jitter_seeds"],
        segment_labels=np.asarray(segment_labels, dtype="U128"),
        noninterpolatable_rows_by_rep=scenario["noninterpolatable_all"],
        noninterpolatable_masked_rows_by_rep=scenario[
            "noninterpolatable_masked"
        ],
        edge_clamped_rows_by_rep=scenario["edge_clamped_all"],
        edge_clamped_masked_rows_by_rep=scenario["edge_clamped_masked"],
        bin_start_local_1m=labels(axis_1m[0]),
        true_count_1m=axis_1m[1],
        estimated_count_1m=scenario["count_1m"],
        bin_start_local_5m=labels(axis_5m[0]),
        true_count_5m=axis_5m[1],
        estimated_count_5m=scenario["count_5m"],
    )


def make_figure(path: Path, time_rows: pd.DataFrame, bin_rows: pd.DataFrame) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    metrics = [
        ("median_abs_error_seconds_median_rep", "Trung vị |sai số giờ|", "Giây", time_rows),
        ("p95_abs_error_seconds_median_rep", "P95 |sai số giờ|", "Giây", time_rows),
        (
            "wrong_bin_masked_pct",
            "Dòng rơi sai ô 1 phút",
            "% dòng bị che",
            bin_rows,
        ),
        ("count_mae_median_rep", "MAE số đếm theo ô 1 phút", "Giao dịch/ô", bin_rows),
    ]
    for axis, (metric, title, ylabel, frame) in zip(axes.flat, metrics):
        subset_all = frame
        if "frequency" in frame.columns:
            subset_all = frame.loc[frame["frequency"].eq("1min")]
        for method in MASK_METHODS:
            for filter_mode in FILTER_MODES:
                subset = subset_all.loc[
                    subset_all["mask_method"].eq(method)
                    & subset_all["filter_mode"].eq(filter_mode)
                    & (
                        subset_all["segment_scope"].eq("all_segments")
                        if "segment_scope" in subset_all.columns
                        else True
                    )
                    & (
                        subset_all["context_type"].eq("all")
                        if "context_type" in subset_all.columns
                        else True
                    )
                ].sort_values("mask_rate_pct")
                if subset.empty:
                    continue
                label = f"{METHOD_LABELS[method]}, {FILTER_LABELS[filter_mode]}"
                axis.plot(
                    subset["mask_rate_pct"],
                    subset[metric],
                    marker="o",
                    label=label,
                )
        axis.set_title(title)
        axis.set_xlabel("Tỷ lệ che (%)")
        axis.set_ylabel(ylabel)
        axis.grid(alpha=0.25)
    axes[0, 0].legend(fontsize=8)
    fig.suptitle("Sai số nội suy B1 theo mặt nạ và bộ lọc", fontsize=14)
    fig.tight_layout()
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def write_reports(
    out: Path,
    mode: str,
    repetitions: int,
    seed: int,
    gap_hours: float,
    sources: list[dict[str, Any]],
    time_frame: pd.DataFrame,
    bin_frame: pd.DataFrame,
    density_frame: pd.DataFrame,
    density_error_frame: pd.DataFrame,
    zero_frame: pd.DataFrame,
    rejection_frame: pd.DataFrame,
    segment_frame: pd.DataFrame,
    segment_status_frame: pd.DataFrame,
    noninterpolatable_frame: pd.DataFrame,
    reweighted_frame: pd.DataFrame,
    max_case_frame: pd.DataFrame,
    filter_threshold: int,
    window: int,
    min_segment: int,
    jitter_counts: dict[str, int] | None,
) -> None:
    segment_metrics = {
        row["segment"]: row for row in segment_frame.to_dict(orient="records")
    }
    segment_rows = []
    for source in sources:
        for segment in source["segments"]:
            metrics = segment_metrics.get(segment["label"], {})
            segment_rows.append(
                {
                    "ngân hàng": source["bank"],
                    "chuỗi": source["family"],
                    "đoạn": segment["label"].rsplit(":", 1)[-1],
                    "dòng giờ thật": segment["n_rows"],
                    "STT đầu": int(segment["stt"].min()),
                    "STT cuối": int(segment["stt"].max()),
                    "giờ đầu": str(pd.Timestamp(segment["timestamp"][0])),
                    "giờ cuối": str(pd.Timestamp(segment["timestamp"][-1])),
                    "đủ ngưỡng min_segment": len(segment["stt"]) >= min_segment,
                    "neo bị lọc ở 0%": metrics.get("filtered_anchors"),
                    "neo tin cậy ở 0%": metrics.get("trusted_anchors"),
                    "neo được cứu ở 0%": metrics.get("actual_rescue_anchors"),
                    "đoạn không có neo": metrics.get("zero_mask_status") == "no_anchors",
                    "ứng viên cứu neo theo chính sách cũ": metrics.get(
                        "legacy_fallback_candidate"
                    ),
                }
            )
    total_splits = sum(source["gap_splits"] for source in sources)
    total_rows = sum(source["n_rows"] for source in sources)
    excluded_rows = sum(
        len(segment["stt"])
        for source in sources
        for segment in source["segments"]
        if len(segment["stt"]) < min_segment
    )
    max_case_text = (
        dataframe_markdown(max_case_frame)
        if not max_case_frame.empty
        else "Không có dòng bị che nội suy được để tính sai số."
    )
    lines = [
        "# Đo sai số nội suy trên B1",
        "",
        f"- Chế độ thời gian: `{mode}`; số lần lặp mỗi điều kiện: {repetitions}; seed gốc: {seed}.",
        f"- B1: {total_rows:,} dòng có giờ thật thuộc 6 chuỗi logic, được chia thành {len(segment_rows)} đoạn tại {total_splits} khoảng ngắt lớn hơn {gap_hours:g} giờ. Các dòng không có giờ (167 dòng) bị loại khỏi mẫu; vị trí STT gốc được giữ.",
        f"- Bộ lọc chính giữ nguyên `WIN={window}` và `OUT_THR={filter_threshold}` giây; chạy song song độ nhạy `filter_on` và `filter_off`.",
        f"- Các mức che là 32,09% và 39,31%. Chỉ số được báo trên mọi đoạn và riêng các đoạn có ít nhất {min_segment} dòng; ngưỡng này loại {excluded_rows:,} dòng B1.",
        "- Mặt nạ đoạn lấy mẫu độ dài từ các đoạn nội suy VCB; đối chứng ngẫu nhiên che cùng số dòng trong từng chuỗi nguồn.",
        "- Sai số thời gian tính trên dòng bị che có thể nội suy được. Dòng không có neo tin cậy trong cùng đoạn được ghi là không nội suy được, không gán giờ và không đưa vào sai số giây; dòng bị chặn về neo một phía được báo riêng.",
        "- Nếu bộ lọc loại mọi mốc trong đoạn, không cứu neo. Bảng riêng ghi số đoạn/lần lặp mà chính sách cũ sẽ cứu một neo.",
        "- Tỷ lệ rơi sai ô báo cả mẫu số dòng bị che và mọi dòng; dòng không nội suy được bị tính sai ô ở cả hai mẫu số. Median/P95 tính mỗi lần lặp rồi lấy trung vị; max là lớn nhất qua các lần lặp.",
        "- Mật độ cục bộ là số dòng/phút trong cùng đoạn nguồn B1. Bảng sai số theo mật độ được đối chiếu với phân bố số dòng/phút VCB từ `series_vcb_main_1min.csv`; tái trọng số 5 phút chỉ có điều kiện trên các dải B1 bao phủ.",
        "- CSV dùng dấu chấm phẩy phân cột, dấu phẩy thập phân. Timestamps là giờ địa phương được phân tích theo UTC+7; không nội suy xuyên qua khoảng ngắt đã tách.",
        f"- Trục chuỗi đếm được đệm {filter_threshold} giây ở hai đầu trong cả hai chế độ để chứa jitter; các ô đệm có count thật bằng 0.",
        "",
        "## Biên ngày và các đoạn B1",
        "",
        "`assign_time.py` nạp hai ngày VCB vào cùng một danh sách `texts/meta`, sau đó thực hiện phát hiện ngoại lệ và nội suy một lượt trên toàn bộ thứ tự dòng; không reset thuật toán theo ngày sao kê. Vì vậy mô phỏng giữ một chuỗi VCB nối liền ở biên hai ngày. B1 được tách theo ngưỡng `--gap-hours` để không nội suy qua khoảng trống thời gian dài.",
        "",
        dataframe_markdown(pd.DataFrame(segment_rows)),
        "",
        "## Độ dài đoạn, mốc bị lọc và trạng thái neo",
        "",
        dataframe_markdown(segment_frame),
        "",
        "Trạng thái neo zero-mask qua các lần lặp:",
        "",
        dataframe_markdown(segment_status_frame),
        "",
        "Trạng thái neo, số dòng không nội suy được và edge-clamp ở từng lần lặp được lưu trong `t4_2_b1_mask_segment_iteration_status.csv`.",
        "",
        "## Sai số thời gian trên dòng bị che",
        "",
        dataframe_markdown(time_frame),
        "",
        "## Sai số đóng ô",
        "",
        dataframe_markdown(bin_frame),
        "",
        "## Sai số theo mật độ và tái trọng số VCB",
        "",
        dataframe_markdown(density_error_frame),
        "",
        dataframe_markdown(reweighted_frame),
        "",
        "Phân bố tham chiếu số dòng theo mật độ/phút:",
        "",
        dataframe_markdown(density_frame),
        "",
        "## Dòng không nội suy được và sai số ở biên",
        "",
        dataframe_markdown(noninterpolatable_frame),
        "",
        "## Dòng có sai số thời gian tuyệt đối lớn nhất trong lần chạy",
        "",
        max_case_text,
        "",
        "## Mốc giờ thật bị bộ lọc loại",
        "",
        "Bảng có hai kiểm tra zero-mask theo chuỗi (sau chia đoạn) và phân bố số mốc bị loại trên các lần mô phỏng. Dòng `unsplit_diagnostic` là kiểm tra trước khi chia theo khoảng ngắt.",
        "",
        dataframe_markdown(rejection_frame),
        "",
        "## Nghiệm thu 0% che",
        "",
        dataframe_markdown(zero_frame),
        "",
        "## Mật độ giao dịch theo phút: VCB so với B1",
        "",
        dataframe_markdown(density_frame),
        "",
        "## Giả định và kiểm tra",
        "",
        "- Ngưỡng khoảng ngắt mặc định là 6 giờ; phân đoạn dùng chênh lệch thời gian giữa hai dòng có giờ thật liên tiếp theo STT. Nếu đổi `--gap-hours`, số đoạn và phạm vi nội suy thay đổi.",
        "- Mask đoạn đặt các run theo độ dài VCB trong các vị trí STT liên tiếp; phần chạy hết số lần thử được bù bằng dòng ngẫu nhiên và số dòng bù được ghi trong `run_metadata.json`.",
        "- `--inject-jitter` cộng phần dư có dấu của các mốc F1/F2 VCB không bị gắn cờ vào giờ B1, lấy mẫu có hoàn lại. Đây là operationalization của nhiễu thứ tự cục bộ, không hoán vị vật lý các dòng.",
        "- Chỉ nạp các khai báo `WIN`, `OUT_THR`, regex và `rmed` từ AST của `assign_time.py`; không import/chạy top-level pipeline có ghi dữ liệu.",
    ]
    if mode == "jitter" and jitter_counts is not None:
        lines.extend(
            [
                "",
                f"Jitter pool: {jitter_counts['trusted_f1_f2']:,} mốc F1/F2 tin cậy; {jitter_counts['excluded_flagged']:,} mốc bị gắn cờ không dùng.",
            ]
        )
    (out / "t4_2_b1_mask_interp_error.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    (out / "t4_2_b1_mask_binning_error.md").write_text(
        "# Sai số số đếm sau khi đóng ô\n\n"
        "Tỷ lệ sai ô báo cả dòng bị che và mọi dòng trong phạm vi; các dòng không nội suy được tính sai. MAE, sai số tương đối trung vị và tương quan được tóm tắt qua các lần lặp.\n\n"
        + dataframe_markdown(bin_frame)
        + "\n",
        encoding="utf-8",
    )
    (out / "t4_2_b1_mask_filter_rejections.md").write_text(
        "# Mốc thật bị bộ lọc loại\n\n"
        + dataframe_markdown(rejection_frame)
        + "\n",
        encoding="utf-8",
    )
    (out / "t4_2_b1_mask_zero_mask_check.md").write_text(
        "# Kiểm tra nghiệm thu 0% che\n\n"
        + dataframe_markdown(zero_frame)
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from ch4_common.io import configure_utf8_console, read_csv, sha256_file
    from ch4_common.seeds import load_seed
    from ch4_common.time import seconds_between

    configure_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", default="outputs/ch4/4_1/features.csv")
    parser.add_argument("--settings", default="config/settings.yaml")
    parser.add_argument(
        "--interp-runs",
        default="outputs/ch4/4_2/17_build_series_v2/t4_2_interp_run_lengths.csv",
    )
    parser.add_argument(
        "--interpolation-by-day",
        default="outputs/ch4/4_2/17_build_series_v2/t4_2_interpolation_by_day.csv",
    )
    parser.add_argument(
        "--vcb-series",
        default="outputs/ch4/4_2/17_build_series_v2/series_vcb_main_1min.csv",
    )
    parser.add_argument("--assign-time", default="src/features/assign_time.py")
    parser.add_argument("--vcb-timed", default="data/processed/vcb_timed.csv")
    parser.add_argument("--gap-hours", type=float, default=6.0)
    parser.add_argument("--min-segment", type=int, default=500)
    parser.add_argument("--out", default="outputs/ch4/4_2/18_b1_mask_interp")
    parser.add_argument("--repetitions", type=int, default=200)
    parser.add_argument(
        "--inject-jitter",
        action="store_true",
        help="Add signed residual jitter sampled from trusted VCB F1/F2 anchors.",
    )
    args = parser.parse_args()
    if args.repetitions < 1:
        raise ValueError("--repetitions must be at least 1.")
    if args.gap_hours <= 0:
        raise ValueError("--gap-hours must be positive.")
    if args.min_segment < 1:
        raise ValueError("--min-segment must be at least 1.")
    input_paths = {
        "features": resolve_path(args.features),
        "settings": resolve_path(args.settings),
        "interp_runs": resolve_path(args.interp_runs),
        "interpolation_by_day": resolve_path(args.interpolation_by_day),
        "vcb_series": resolve_path(args.vcb_series),
        "assign_time": resolve_path(args.assign_time),
    }
    if args.inject_jitter:
        input_paths["vcb_timed"] = resolve_path(args.vcb_timed)
    out = resolve_path(args.out)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite existing output directory: {out}")
    seed = load_seed(input_paths["settings"])
    window, outlier_threshold, rmed = load_assign_time_primitives(
        input_paths["assign_time"]
    )
    features = read_csv(input_paths["features"], dtype=str, keep_default_na=False)
    require_columns(
        features,
        {
            "row_id",
            "cohort",
            "bank",
            "stt",
            "t_est",
            "time_source",
            "time_truth_available",
        },
        "features",
    )
    b1_mask = features["cohort"].eq("B1") & parse_truth_column(
        features.loc[features["cohort"].eq("B1"), "time_truth_available"]
    ).reindex(features.index, fill_value=False)
    b1_true_times = pd.to_datetime(
        features.loc[b1_mask, "t_est"], errors="coerce"
    )
    if b1_true_times.empty or b1_true_times.isna().any():
        raise ValueError("B1 true-time rows are empty or have invalid t_est values.")
    origin = b1_true_times.min().floor("5min")
    sources, gap_count = build_source_streams(
        features, origin, args.gap_hours, seconds_between
    )
    run_table = read_csv(input_paths["interp_runs"])
    require_columns(run_table, {"run_length_rows"}, "VCB interpolation runs")
    run_length_pool = pd.to_numeric(
        run_table["run_length_rows"], errors="raise"
    ).to_numpy(dtype=np.int64)
    if len(run_length_pool) == 0 or (run_length_pool < 1).any():
        raise ValueError("VCB run-length input must contain positive lengths.")
    daily = read_csv(
        input_paths["interpolation_by_day"], dtype=str, keep_default_na=False
    )
    require_columns(daily, {"day", "interp_pct"}, "VCB interpolation rates")
    targets = daily.loc[daily["day"].isin({"2024-09-13", "2024-09-14"})]
    if len(targets) != 2:
        raise ValueError("Expected interpolation rates for VCB statement dates 13 and 14.")
    actual_rates = pd.to_numeric(targets["interp_pct"], errors="raise").to_numpy()
    if not np.allclose(actual_rates, np.asarray(RATES) * 100, atol=0.01, rtol=0):
        raise ValueError(
            "Stored daily interpolation rates no longer match 32.09% and 39.31%."
        )
    jitter_residuals = None
    jitter_counts: dict[str, int] | None = None
    if args.inject_jitter:
        jitter_residuals, jitter_counts = load_jitter_residuals(
            input_paths["vcb_timed"], rmed, origin, seconds_between
        )
    vcb_series = read_csv(input_paths["vcb_series"])
    density_by_segment, density_rows, vcb_row_shares = make_density_profiles(
        features, sources, vcb_series
    )
    b1_density_bands = {
        density_label(int(count))
        for density_map in density_by_segment.values()
        for count in density_map.values()
    }
    all_times = np.concatenate(
        [segment["timestamp"] for source in sources for segment in source["segments"]]
    )
    axis_1m = make_axis(all_times, 60, origin, seconds_between)
    axis_5m = make_axis(all_times, 300, origin, seconds_between)
    axis_1m = pad_axis(axis_1m, 60, outlier_threshold)
    axis_5m = pad_axis(axis_5m, 300, outlier_threshold)
    zero_frame, rejection_frame, segment_frame = zero_mask_checks(
        sources, rmed, outlier_threshold
    )
    rejection_frame = pd.concat(
        [
            unsplit_rejection_profile(sources, rmed, outlier_threshold),
            rejection_frame,
        ],
        ignore_index=True,
    )

    seed_probe = np.random.SeedSequence([seed, 0, 0, 0, 0, 0])
    probe_a = np.random.default_rng(seed_probe).integers(0, 2**31, size=100)
    probe_b = np.random.default_rng(
        np.random.SeedSequence([seed, 0, 0, 0, 0, 0])
    ).integers(0, 2**31, size=100)
    if not np.array_equal(probe_a, probe_b):
        raise AssertionError("Seed reproducibility check failed.")

    out.mkdir(parents=True, exist_ok=False)
    mode = "jitter" if args.inject_jitter else "baseline"
    scenario_results: list[dict[str, Any]] = []
    for rate_index in range(len(RATES)):
        for method_index in range(len(MASK_METHODS)):
            for filter_mode in FILTER_MODES:
                result = run_scenario(
                    sources=sources,
                    rate_index=rate_index,
                    method_index=method_index,
                    filter_mode=filter_mode,
                    repetitions=args.repetitions,
                    root_seed=seed,
                    run_length_pool=run_length_pool,
                    rmed=rmed,
                    outlier_threshold=outlier_threshold,
                    jitter_residuals=jitter_residuals,
                    density_by_segment=density_by_segment,
                    vcb_row_shares=vcb_row_shares,
                    b1_density_bands=b1_density_bands,
                    axis_1m=axis_1m,
                    axis_5m=axis_5m,
                    min_segment=args.min_segment,
                )
                scenario_results.append(result)
                safe_name = (
                    f"{result['mask_rate_pct']:.2f}_"
                    f"{result['mask_method']}_{result['filter_mode']}"
                )
                segment_labels = [
                    segment["label"]
                    for source in sources
                    for segment in source["segments"]
                ]
                write_npz(
                    out / f"t4_3_b1_mask_counts_{safe_name}.npz",
                    result,
                    axis_1m,
                    axis_5m,
                    origin,
                    seed,
                    mode,
                    segment_labels,
                )
    time_frame = pd.DataFrame(
        [row for result in scenario_results for row in result["time_rows"]]
    )
    bin_frame = pd.DataFrame(
        [row for result in scenario_results for row in result["bin_rows"]]
    )
    density_error_frame = pd.DataFrame(
        [
            {
                "mask_rate_pct": result["mask_rate_pct"],
                "mask_method": result["mask_method"],
                "filter_mode": result["filter_mode"],
                **row,
            }
            for result in scenario_results
            for row in result["density_rows"]
        ]
    )
    reweighted_frame = pd.DataFrame(
        [
            {
                "mask_rate_pct": result["mask_rate_pct"],
                "mask_method": result["mask_method"],
                "filter_mode": result["filter_mode"],
                **row,
            }
            for result in scenario_results
            for row in result["reweighted_rows"]
        ]
    )
    segment_status_frame = pd.DataFrame(
        [row for result in scenario_results for row in result["segment_status_rows"]]
    )
    segment_iteration_frame = pd.DataFrame(
        [
            {
                "mask_rate_pct": result["mask_rate_pct"],
                "mask_method": result["mask_method"],
                "filter_mode": result["filter_mode"],
                **row,
            }
            for result in scenario_results
            for row in result["segment_iteration_rows"]
        ]
    )
    noninterpolatable_frame = pd.DataFrame(
        [
            {
                "mask_rate_pct": result["mask_rate_pct"],
                "mask_method": result["mask_method"],
                "filter_mode": result["filter_mode"],
                **row,
            }
            for result in scenario_results
            for row in result["noninterpolatable_rows"]
        ]
    )
    max_case_frame = pd.DataFrame(
        [
            {
                "mask_rate_pct": result["mask_rate_pct"],
                "mask_method": result["mask_method"],
                "filter_mode": result["filter_mode"],
                **result["max_case"],
            }
            for result in scenario_results
            if result["max_case"] is not None
        ]
    )
    rejection_rows = [
        row
        for result in scenario_results
        for row in result["rejection_rows"]
    ]
    rejection_frame = pd.concat(
        [rejection_frame, pd.DataFrame(rejection_rows)], ignore_index=True
    )
    density_frame = pd.DataFrame(density_rows)
    zero_frame.to_csv(
        out / "t4_2_b1_mask_zero_mask_check.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    rejection_frame.to_csv(
        out / "t4_2_b1_mask_filter_rejections.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    time_frame.to_csv(
        out / "t4_2_b1_mask_interp_error.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    bin_frame.to_csv(
        out / "t4_2_b1_mask_binning_error.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    density_frame.to_csv(
        out / "t4_2_b1_mask_density_profile.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    density_error_frame.to_csv(
        out / "t4_2_b1_mask_density_error.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    reweighted_frame.to_csv(
        out / "t4_2_b1_mask_vcb_density_reweight.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    segment_frame.to_csv(
        out / "t4_2_b1_mask_segment_status_zero_mask.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    segment_status_frame.to_csv(
        out / "t4_2_b1_mask_segment_status_simulation.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    segment_iteration_frame.to_csv(
        out / "t4_2_b1_mask_segment_iteration_status.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    noninterpolatable_frame.to_csv(
        out / "t4_2_b1_mask_noninterpolatable.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    max_case_frame.to_csv(
        out / "t4_2_b1_mask_max_error_case.csv",
        index=False,
        encoding="utf-8-sig",
        sep=";",
        decimal=",",
    )
    make_figure(out / "f4_3_b1_mask_effect.png", time_frame, bin_frame)
    write_reports(
        out,
        mode,
        args.repetitions,
        seed,
        args.gap_hours,
        sources,
        time_frame,
        bin_frame,
        density_frame,
        density_error_frame,
        zero_frame,
        rejection_frame,
        segment_frame,
        segment_status_frame,
        noninterpolatable_frame,
        reweighted_frame,
        max_case_frame,
        outlier_threshold,
        window,
        args.min_segment,
        jitter_counts,
    )
    import matplotlib as mpl

    output_files = [
        path
        for path in out.iterdir()
        if path.is_file() and path.name != "run_metadata.json"
    ]
    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "parameters": vars(args),
        "mode": mode,
        "seed": seed,
        "repetitions_per_condition": args.repetitions,
        "library_versions": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "matplotlib": mpl.__version__,
        },
        "method": {
            "mask_rates_pct": [rate * 100 for rate in RATES],
            "mask_methods": list(MASK_METHODS),
            "filter_modes": list(FILTER_MODES),
            "gap_hours": args.gap_hours,
            "gap_split_count": gap_count,
            "segment_count": sum(len(source["segments"]) for source in sources),
            "local_window_rows": window,
            "outlier_threshold_seconds": outlier_threshold,
            "count_axis_padding_seconds": outlier_threshold,
            "seconds_conversion": "ch4_common.seconds_between via Series.dt.total_seconds",
            "assign_time_boundary": (
                "Both VCB statement dates are concatenated and processed as one "
                "ordered sequence; B1 is segmented at event-time gaps above gap_hours."
            ),
            "interpolation": (
                "linear interpolation over original STT positions using "
                "rmed(trusted_anchor_times); no anchor rescue, no-anchor segments "
                "remain unassigned, and one-sided estimates are endpoint-clamped"
            ),
            "min_segment_rows": args.min_segment,
            "wrong_bin_denominators": (
                "masked rows and all rows, with unassigned rows counted as wrong"
            ),
            "density_reweighting": (
                "5-minute wrong-bin rate reweighted to VCB row shares only over "
                "density bands represented in B1"
            ),
            "jitter": (
                "add signed residual sampled with replacement from trusted VCB F1/F2 "
                "anchors; no physical row permutation"
                if args.inject_jitter
                else "disabled"
            ),
            "seed_derivation": (
                "numpy SeedSequence([root_seed, rate_index, method_index, "
                "repetition, source_index, purpose])"
            ),
            "relative_count_error_denominator": "true count > 0 bins only",
        },
        "row_counts": {
            "B1_time_truth_rows": int(sum(source["n_rows"] for source in sources)),
            "B1_logical_source_streams": len(sources),
            "B1_interpolation_segments": int(
                sum(len(source["segments"]) for source in sources)
            ),
            "B1_long_gap_splits": int(gap_count),
            "VCB_run_length_pool": int(len(run_length_pool)),
            "VCB_jitter_residuals": (
                int(len(jitter_residuals)) if jitter_residuals is not None else 0
            ),
        },
        "jitter_residual_counts": jitter_counts,
        "zero_mask_checks": zero_frame.to_dict(orient="records"),
        "noninterpolatable_summary": noninterpolatable_frame.to_dict(
            orient="records"
        ),
        "sha256_inputs": {
            name: sha256_file(path) for name, path in input_paths.items()
        },
        "sha256_outputs": {
            str(path.resolve()): sha256_file(path) for path in output_files
        },
    }
    (out / "run_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Mode: {mode}; reps/condition: {args.repetitions}; seed: {seed}; "
        f"gap threshold: {args.gap_hours:g} hours; segments: "
        f"{metadata['row_counts']['B1_interpolation_segments']}."
    )
    print("Zero-mask checks:")
    print(zero_frame.to_string(index=False))
    print("Key binning results:")
    print(
        bin_frame.loc[
            bin_frame["frequency"].eq("1min")
            & bin_frame["segment_scope"].eq("all_segments"),
            [
                "mask_rate_pct",
                "mask_method",
                "filter_mode",
                "wrong_bin_masked_pct",
                "wrong_bin_all_pct",
                "count_mae_median_rep",
            ],
        ].to_string(index=False)
    )
    print("Non-interpolatable and edge-clamped rows:")
    print(noninterpolatable_frame.to_string(index=False))
    print("VCB-density-weighted 5-minute wrong-bin rates:")
    print(reweighted_frame.to_string(index=False))
    print(f"Outputs: {out}")


if __name__ == "__main__":
    main()
