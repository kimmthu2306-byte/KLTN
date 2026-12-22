"""Build a versioned addendum for Chapter 4.2 time diagnostics.

Run from the repository root:
    python src/41_ch4_diagnostics_v1.py

The output directory must not already exist; existing research artifacts are
never replaced.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
TIMED_PATH = ROOT / "data/processed/vcb_timed.csv"
SERIES_DIR = ROOT / "outputs/ch4/4_2/17_build_series_v2"
OUTPUT_DIR = ROOT / "outputs/ch4/4_2/analysis_bundle_v3"
WINDOW = 51
REPETITIONS = 5
SEED = 42


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def quantile(values: np.ndarray, probability: float) -> float:
    return float(np.quantile(values, probability)) if len(values) else float("nan")


def write_csv(frame: pd.DataFrame, name: str) -> None:
    frame.to_csv(OUTPUT_DIR / name, index=False, encoding="utf-8-sig")


def make_order_tables(timed: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    metrics: list[dict[str, object]] = []
    local_metrics: list[dict[str, object]] = []
    trusted = timed.loc[timed["time_source"].isin(["F1", "F2"])].copy()
    original_anchors = timed.loc[
        timed["channel"].isin(["F1", "F2"]) & timed["t_exact"].notna()
    ].copy()

    for day, day_frame in timed.groupby("day", sort=True):
        anchors = trusted.loc[trusted["day"].eq(day)].sort_values("STT").copy()
        seconds = anchors["t_exact"].astype("int64").to_numpy() / 1e9
        anchors["time_seconds"] = seconds
        anchors["local_median"] = (
            anchors["time_seconds"]
            .rolling(WINDOW, center=True, min_periods=1)
            .median()
            .to_numpy()
        )
        anchors["local_deviation_seconds"] = (
            anchors["time_seconds"] - anchors["local_median"]
        ).abs()

        for source, source_frame in [("all", anchors), *list(anchors.groupby("time_source"))]:
            source_frame = source_frame.sort_values("STT")
            stt = source_frame["STT"].to_numpy(dtype=np.int64)
            times = source_frame["time_seconds"].to_numpy(dtype=float)
            pairs = (np.diff(stt) == 1) if len(stt) > 1 else np.array([], dtype=bool)
            reversals = (np.diff(times) < 0) if len(times) > 1 else np.array([], dtype=bool)
            applicable = reversals[pairs]
            metrics.append({
                "statement_day": str(day),
                "time_source": source,
                "n_anchor_rows": int(len(source_frame)),
                "spearman_stt_vs_time": float(source_frame["STT"].corr(
                    pd.to_numeric(source_frame["t_exact"].astype("int64")),
                    method="spearman",
                )),
                "n_adjacent_truth_pairs": int(pairs.sum()),
                "n_adjacent_order_reversals": int(applicable.sum()),
            })

        raw_anchors = original_anchors.loc[original_anchors["day"].eq(day)].sort_values("STT").copy()
        raw_seconds = (raw_anchors["t_exact"].astype("int64").to_numpy() / 1e9)
        raw_anchors["local_median"] = pd.Series(raw_seconds).rolling(
            WINDOW, center=True, min_periods=1
        ).median().to_numpy()
        raw_anchors["local_deviation_seconds"] = np.abs(raw_seconds - raw_anchors["local_median"].to_numpy())
        for source, source_frame in raw_anchors.groupby("channel", sort=True):
            deviation = source_frame["local_deviation_seconds"].to_numpy(dtype=float)
            local_metrics.append({
                "statement_day": str(day),
                "original_time_source": source,
                "window_rows": WINDOW,
                "n_anchor_rows": int(len(deviation)),
                "deviation_p50_seconds": quantile(deviation, 0.50),
                "deviation_p95_seconds": quantile(deviation, 0.95),
                "deviation_max_seconds": float(np.max(deviation)) if len(deviation) else float("nan"),
            })

    return pd.DataFrame(metrics), pd.DataFrame(local_metrics)


def interpolate_holdouts(timed: pd.DataFrame) -> pd.DataFrame:
    rng = np.random.default_rng(SEED)
    results: list[dict[str, object]] = []
    scenarios = [
        ("random_20pct", 0.2),
        ("random_50pct", 0.5),
        ("block_30_anchors", None),
    ]

    for day, frame in timed.groupby("day", sort=True):
        frame = frame.sort_values("STT").reset_index(drop=True)
        exact_seconds = (frame["t_exact"] - pd.Timestamp("1970-01-01")).dt.total_seconds().to_numpy()
        trusted = np.flatnonzero(frame["time_source"].isin(["F1", "F2"]).to_numpy() & np.isfinite(exact_seconds))
        for label, fraction in scenarios:
            errors: list[np.ndarray] = []
            wrong_1m: list[np.ndarray] = []
            wrong_5m: list[np.ndarray] = []
            hold_counts: list[int] = []

            for _ in range(REPETITIONS):
                if fraction is not None:
                    hold = np.sort(rng.choice(trusted, int(fraction * len(trusted)), replace=False))
                else:
                    block_count = int(0.2 * len(trusted) / 30)
                    starts = rng.choice(len(trusted) - 30, size=block_count, replace=False)
                    hold = np.unique(np.concatenate([trusted[start:start + 30] for start in starts]))

                keep = np.setdiff1d(trusted, hold)
                smooth = pd.Series(exact_seconds[keep]).rolling(
                    WINDOW, center=True, min_periods=1
                ).median().to_numpy()
                estimated = np.interp(np.arange(len(frame)), keep, smooth)[hold]
                truth = exact_seconds[hold]
                error = np.abs(estimated - truth)
                errors.append(error)
                hold_counts.append(len(hold))
                for width, bucket_errors in ((60, wrong_1m), (300, wrong_5m)):
                    truth_bin = np.floor(truth / width)
                    estimate_bin = np.floor(estimated / width)
                    bucket_errors.append(truth_bin != estimate_bin)

            all_errors = np.concatenate(errors)
            wrong_minute = np.concatenate(wrong_1m)
            wrong_five_minute = np.concatenate(wrong_5m)
            results.append({
                "statement_day": str(day),
                "scenario": label,
                "repetitions": REPETITIONS,
                "seed": SEED,
                "n_held_out_total": int(len(all_errors)),
                "median_abs_error_seconds": quantile(all_errors, 0.50),
                "p90_abs_error_seconds": quantile(all_errors, 0.90),
                "p95_abs_error_seconds": quantile(all_errors, 0.95),
                "max_abs_error_seconds": float(np.max(all_errors)),
                "wrong_1min_bin_rate": float(wrong_minute.mean()),
                "wrong_5min_bin_rate": float(wrong_five_minute.mean()),
                "held_out_per_repetition_mean": float(np.mean(hold_counts)),
            })

    return pd.DataFrame(results)


def make_series_tables() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    main = pd.read_csv(SERIES_DIR / "series_vcb_main_5min.csv", parse_dates=["bin_start"])
    secondary = pd.read_csv(SERIES_DIR / "series_vcb_secondary_5min.csv", parse_dates=["bin_start"])
    merged = main[["bin_start", "count"]].merge(
        secondary[["bin_start", "count"]], on="bin_start", suffixes=("_main", "_secondary"),
        validate="one_to_one",
    )
    descriptions = []
    for series_name, values in (("main", merged["count_main"]), ("secondary", merged["count_secondary"])):
        descriptions.append({
            "series": series_name,
            "n_bins": int(len(values)),
            "zero_count_bins": int((values == 0).sum()),
            "mean_rows_per_bin": float(values.mean()),
            "variance_rows_per_bin_sample": float(values.var(ddof=1)),
            "total_rows": int(values.sum()),
        })
    difference = merged["count_main"] - merged["count_secondary"]
    comparison = pd.DataFrame([{
        "n_common_bins": int(len(merged)),
        "pearson_correlation": float(merged["count_main"].corr(merged["count_secondary"], method="pearson")),
        "spearman_correlation": float(merged["count_main"].corr(merged["count_secondary"], method="spearman")),
        "bins_with_different_counts": int((difference != 0).sum()),
        "mean_signed_difference_main_minus_secondary": float(difference.mean()),
        "mean_absolute_bin_difference": float(difference.abs().mean()),
        "total_absolute_bin_difference": int(difference.abs().sum()),
        "max_absolute_bin_difference": int(difference.abs().max()),
        "main_total_rows": int(merged["count_main"].sum()),
        "secondary_total_rows": int(merged["count_secondary"].sum()),
    }])
    return merged, pd.DataFrame(descriptions), comparison


def make_plot(merged: pd.DataFrame) -> None:
    fig, axes = plt.subplots(2, 1, figsize=(14, 8), sharey=True, constrained_layout=True)
    palette = {"main": "#16697A", "secondary": "#D1495B"}
    for axis, date in zip(axes, ("2024-09-13", "2024-09-14")):
        day = merged.loc[merged["bin_start"].dt.strftime("%Y-%m-%d").eq(date)]
        axis.step(day["bin_start"], day["count_main"], where="mid", color=palette["main"],
                  linewidth=1.35, label="Chuỗi chính")
        axis.step(day["bin_start"], day["count_secondary"], where="mid", color=palette["secondary"],
                  linewidth=1.1, alpha=0.9, label="Chuỗi phụ")
        axis.set_title(pd.Timestamp(date).strftime("%d/%m/%Y"), loc="left", fontweight="bold")
        axis.set_ylabel("Số giao dịch / 5 phút")
        axis.grid(axis="y", color="#D9E1E5", linewidth=0.7)
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=day["bin_start"].dt.tz))
        axis.xaxis.set_major_locator(mdates.HourLocator(interval=2))
        axis.legend(frameon=False, loc="upper right")
    axes[-1].set_xlabel("Giờ sự kiện (`t_est`, giờ địa phương)")
    fig.suptitle("VCB: chuỗi đếm 5 phút, chuỗi chính và phụ", fontsize=14, fontweight="bold")
    fig.savefig(OUTPUT_DIR / "f4_2_vcb_5min_main_secondary.png", dpi=180, facecolor="white")
    plt.close(fig)


def make_date_and_tail_tables(timed: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    frame = timed.copy()
    frame["event_date"] = frame["t_est"].dt.strftime("%Y-%m-%d")
    statement_date = frame["day"].astype(str).str.slice(0, 4) + "-" + frame["day"].astype(str).str.slice(4, 6) + "-" + frame["day"].astype(str).str.slice(6, 8)
    frame["statement_date"] = statement_date
    date_rows = []
    for day, group in frame.groupby("day", sort=True):
        mask = group["event_date"].ne(group["statement_date"])
        date_rows.append({
            "statement_day": str(day),
            "rows": int(len(group)),
            "rows_event_date_mismatch": int(mask.sum()),
            "mismatch_rate": float(mask.mean()),
            "t_est_event_date_counts": json.dumps(group["event_date"].value_counts().sort_index().to_dict()),
        })

    end_day = frame.loc[frame["day"].astype(str).eq("20240914")].sort_values("STT")
    last_timestamp = end_day["t_est"].max()
    last_bin = last_timestamp.floor("5min")
    last_bin_rows = int((end_day["t_est"].dt.floor("5min") == last_bin).sum())
    tail = end_day.tail(20)[["day", "STT", "Date", "t_est", "time_source", "amount"]].copy()
    tail["is_last_5min_bin"] = tail["t_est"].dt.floor("5min").eq(last_bin)
    tail_summary = pd.DataFrame([{
        "statement_day": "20240914",
        "statement_rows": int(len(end_day)),
        "last_stt": int(end_day["STT"].max()),
        "last_event_time": last_timestamp.isoformat(sep=" "),
        "last_5min_bin_start": last_bin.isoformat(sep=" "),
        "rows_in_last_5min_bin": last_bin_rows,
        "amount_sum_parsed_rows_vnd": int(end_day["amount"].sum()),
        "last_20_rows_included": int(len(tail)),
    }])
    return pd.DataFrame(date_rows), tail_summary, tail


def main() -> None:
    required = [TIMED_PATH, SERIES_DIR / "series_vcb_main_5min.csv", SERIES_DIR / "series_vcb_secondary_5min.csv"]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required inputs: {missing}")
    if OUTPUT_DIR.exists():
        raise FileExistsError(f"Refusing to overwrite existing output directory: {OUTPUT_DIR}")
    OUTPUT_DIR.mkdir(parents=True)

    timed = pd.read_csv(TIMED_PATH, dtype={"STT": "int64", "day": "int64"}, keep_default_na=False)
    timed["t_exact"] = pd.to_datetime(timed["t_exact"].replace("", pd.NA), errors="coerce")
    timed["t_est"] = pd.to_datetime(timed["t_est"], errors="coerce")
    timed["amount"] = pd.to_numeric(timed["amount"], errors="coerce").fillna(0).astype("int64")

    order, local = make_order_tables(timed)
    holdout = interpolate_holdouts(timed)
    merged, descriptions, comparison = make_series_tables()
    date_checks, tail_summary, tail_rows = make_date_and_tail_tables(timed)

    write_csv(order, "t4_2_order_by_day_and_source.csv")
    write_csv(local, "t4_2_local_deviation_by_source.csv")
    write_csv(holdout, "t4_2_holdout_interpolation_metrics.csv")
    write_csv(descriptions, "t4_2_5min_series_description.csv")
    write_csv(comparison, "t4_2_5min_series_comparison.csv")
    write_csv(date_checks, "t4_2_statement_event_date_check.csv")
    write_csv(tail_summary, "t4_2_20240914_tail_summary.csv")
    write_csv(tail_rows, "t4_2_20240914_last_20_rows.csv")
    make_plot(merged)

    input_paths = [TIMED_PATH, *required[1:]]
    metadata = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "script": str(Path(__file__).relative_to(ROOT)),
        "parameters": {"window_rows": WINDOW, "holdout_repetitions": REPETITIONS, "seed": SEED,
                       "holdout_scenarios": ["random_20pct", "random_50pct", "block_30_anchors"]},
        "inputs": {str(path.relative_to(ROOT)): sha256(path) for path in input_paths},
        "time_method": "trusted F1/F2 anchors; centered rolling median; linear interpolation by row position",
        "series_scope": "all selected VCB statement-date rows; event-time bins use t_est; comparison over common 5-minute axis",
        "files": sorted(path.name for path in OUTPUT_DIR.iterdir()),
    }
    (OUTPUT_DIR / "run_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Created {OUTPUT_DIR.relative_to(ROOT)}")
    print(descriptions.to_string(index=False))
    print(comparison.to_string(index=False))
    print(holdout.to_string(index=False))
    print(tail_summary.to_string(index=False))


if __name__ == "__main__":
    main()