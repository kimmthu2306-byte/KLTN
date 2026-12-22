#!/usr/bin/env python3
"""Build time-bin series and hourly anchor-density tables for Chapter 4."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
LOCAL_TZ = timezone(timedelta(hours=7), name="UTC+07:00")
TAIL_HOURS = tuple(range(18, 24))


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Expected an ISO date (YYYY-MM-DD), received {value!r}."
        ) from exc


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
        return f"{float(value):,.{decimals}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return str(value).replace("|", r"\|")


def dataframe_markdown(frame: pd.DataFrame, limit: int | None = None) -> str:
    shown = frame if limit is None else frame.head(limit)
    if shown.empty:
        return "_Không có dòng._"
    headers = [str(column) for column in shown.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in shown.itertuples(index=False, name=None):
        lines.append("| " + " | ".join(format_number(value) for value in row) + " |")
    if limit is not None and len(frame) > limit:
        lines.append(f"\n_Đang hiển thị {limit:,}/{len(frame):,} dòng; CSV chứa bảng đầy đủ._")
    return "\n".join(lines)


def bin_axis(frame: pd.DataFrame, frequency: str) -> pd.DatetimeIndex:
    if frame.empty:
        raise ValueError("Cannot create time bins for an empty series.")
    start = frame["timestamp_local"].min().floor(frequency)
    end = frame["timestamp_local"].max().floor(frequency)
    return pd.date_range(start=start, end=end, freq=frequency)


def build_series(
    frame: pd.DataFrame,
    frequency: str,
    axis: pd.DatetimeIndex | None = None,
) -> pd.DataFrame:
    if frame.empty:
        raise ValueError("Cannot build a series from an empty input.")
    bins = axis if axis is not None else bin_axis(frame, frequency)
    work = frame.copy()
    work["bin_start"] = work["timestamp_local"].dt.floor(frequency)
    work["is_interp"] = work["time_source"].eq("interp")
    observed = (
        work.groupby("bin_start", sort=True)
        .agg(
            count=("row_id", "size"),
            total_amount=("amount_numeric", "sum"),
            n_anchor_rows=("truth", "sum"),
            n_interp=("is_interp", "sum"),
        )
        .reindex(bins)
    )
    observed[["count", "total_amount", "n_anchor_rows", "n_interp"]] = observed[
        ["count", "total_amount", "n_anchor_rows", "n_interp"]
    ].fillna(0)
    observed["count"] = observed["count"].astype("int64")
    observed["total_amount"] = observed["total_amount"].round().astype("int64")
    observed["n_anchor_rows"] = observed["n_anchor_rows"].astype("int64")
    observed["share_interp"] = np.divide(
        observed["n_interp"].to_numpy(dtype=float),
        observed["count"].to_numpy(dtype=float),
        out=np.zeros(len(observed), dtype=float),
        where=observed["count"].to_numpy(dtype=float) > 0,
    )
    observed.index.name = "bin_start"
    result = observed.reset_index()[
        ["bin_start", "count", "total_amount", "n_anchor_rows", "share_interp"]
    ]
    result["bin_start"] = result["bin_start"].map(lambda value: value.isoformat())
    return result


def series_markdown(name: str, series: pd.DataFrame) -> str:
    lines = [
        f"# {name}",
        "",
        "CSV là chuỗi đầy đủ. `share_interp` là tỷ lệ từ 0 đến 1; các ô trống "
        "có `count=0`, tổng tiền và số mốc bằng 0.",
        "",
        f"- Số ô: {len(series):,}.",
        f"- Tổng `count`: {int(series['count'].sum()):,}.",
        f"- Tổng `total_amount`: {int(series['total_amount'].sum()):,} VND.",
        f"- Số ô có `count=0`: {int(series['count'].eq(0).sum()):,}.",
        f"- Tổng `n_anchor_rows`: {int(series['n_anchor_rows'].sum()):,}.",
        f"- Tổng giao dịch nội suy: "
        f"{int(round((series['count'] * series['share_interp']).sum())):,}.",
        "",
        "## Các ô đầu",
        "",
        dataframe_markdown(series.head(10)),
        "",
        "## Các ô cuối",
        "",
        dataframe_markdown(series.tail(10)),
        "",
    ]
    return "\n".join(lines)


def compute_interpolation_by_day(vcb: pd.DataFrame) -> pd.DataFrame:
    result = (
        vcb.assign(interp=vcb["time_source"].eq("interp").astype("int64"))
        .groupby("transaction_date", sort=True)
        .agg(total_rows=("row_id", "size"), interp_rows=("interp", "sum"))
        .rename_axis("day")
        .reset_index()
    )
    result["interp_pct"] = result["interp_rows"] / result["total_rows"] * 100
    return result


def compare_interpolation_summary(
    computed: pd.DataFrame, existing: pd.DataFrame
) -> bool:
    require_columns(
        existing, {"day", "total_rows", "interp_rows", "interp_pct"}, "interpolation summary"
    )
    left = computed.sort_values("day").reset_index(drop=True)
    right = existing.loc[existing["day"].isin(left["day"])].copy()
    right = right.sort_values("day").reset_index(drop=True)
    if len(left) != len(right) or left["day"].tolist() != right["day"].tolist():
        return False
    for column in ("total_rows", "interp_rows"):
        if not np.array_equal(
            pd.to_numeric(left[column]).to_numpy(),
            pd.to_numeric(right[column]).to_numpy(),
        ):
            return False
    return bool(
        np.allclose(
            pd.to_numeric(left["interp_pct"]).to_numpy(),
            pd.to_numeric(right["interp_pct"]).to_numpy(),
            rtol=0,
            atol=1e-10,
        )
    )


def compute_anchor_density(vcb: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    from ch4_common.time import seconds_between

    channels = sorted(
        value if value else "unknown" for value in vcb["channel"].astype(str).unique()
    )
    channel_column = {
        channel: "channel_share_pct__"
        + re.sub(r"[^A-Za-z0-9]+", "_", channel).strip("_").lower()
        for channel in channels
    }
    count_column = {
        channel: "channel_rows__"
        + re.sub(r"[^A-Za-z0-9]+", "_", channel).strip("_").lower()
        for channel in channels
    }
    work = vcb.copy()
    work["channel_label"] = work["channel"].astype(str).replace("", "unknown")
    gaps: dict[tuple[str, int], dict[str, list[float]]] = {}
    for day, frame in work.groupby("transaction_date", sort=True):
        anchors = frame.loc[frame["truth"]].sort_values("stt_num", kind="stable")
        if len(anchors) < 2:
            continue
        stt = anchors["stt_num"].to_numpy(dtype=np.int64)
        gap_seconds = seconds_between(
            anchors["timestamp_local"].iloc[1:].reset_index(drop=True),
            anchors["timestamp_local"].iloc[:-1].reset_index(drop=True),
        ).abs().to_numpy(dtype=float)
        for index in range(1, len(anchors)):
            row_gap = int(stt[index] - stt[index - 1])
            if row_gap <= 0:
                raise ValueError(f"Non-increasing STT among VCB anchors on {day}.")
            hour = int(anchors.iloc[index]["timestamp_local"].hour)
            key = (str(day), hour)
            gaps.setdefault(key, {"rows": [], "seconds": []})
            gaps[key]["rows"].append(float(row_gap))
            gaps[key]["seconds"].append(float(gap_seconds[index - 1]))

    records: list[dict[str, object]] = []
    for day in sorted(work["transaction_date"].unique()):
        day_frame = work.loc[work["transaction_date"].eq(day)]
        for hour in range(24):
            hour_frame = day_frame.loc[day_frame["timestamp_local"].dt.hour.eq(hour)]
            n_rows = int(len(hour_frame))
            n_anchors = int(hour_frame["truth"].sum())
            gap_values = gaps.get((str(day), hour), {"rows": [], "seconds": []})
            gap_rows = np.asarray(gap_values["rows"], dtype=float)
            gap_seconds = np.asarray(gap_values["seconds"], dtype=float)
            row: dict[str, object] = {
                "statement_date": str(day),
                "hour_local": hour,
                "n_rows": n_rows,
                "n_anchor_rows": n_anchors,
                "n_F1_anchors": int(hour_frame["time_source"].eq("F1").sum()),
                "n_F2_anchors": int(hour_frame["time_source"].eq("F2").sum()),
                "anchor_share_pct": n_anchors / n_rows * 100 if n_rows else 0.0,
                "n_anchor_intervals": int(len(gap_rows)),
                "gap_rows_median": float(np.median(gap_rows)) if len(gap_rows) else np.nan,
                "gap_rows_p95": float(np.quantile(gap_rows, 0.95)) if len(gap_rows) else np.nan,
                "gap_rows_max": float(np.max(gap_rows)) if len(gap_rows) else np.nan,
                "gap_seconds_median": (
                    float(np.median(gap_seconds)) if len(gap_seconds) else np.nan
                ),
                "gap_seconds_p95": (
                    float(np.quantile(gap_seconds, 0.95)) if len(gap_seconds) else np.nan
                ),
                "gap_seconds_max": (
                    float(np.max(gap_seconds)) if len(gap_seconds) else np.nan
                ),
            }
            if row["n_F1_anchors"] + row["n_F2_anchors"] != n_anchors:
                raise AssertionError(
                    f"F1/F2 counts do not sum to anchors on {day} at hour {hour}."
                )
            for channel in channels:
                channel_rows = int(hour_frame["channel_label"].eq(channel).sum())
                row[count_column[channel]] = channel_rows
                row[channel_column[channel]] = (
                    channel_rows / n_rows * 100 if n_rows else 0.0
                )
            channel_shares = [row[channel_column[channel]] for channel in channels]
            if n_rows and not np.isclose(sum(channel_shares), 100.0, atol=1e-8):
                raise AssertionError(
                    f"Channel shares do not sum to 100% on {day} at hour {hour}."
                )
            records.append(row)
    return pd.DataFrame(records), channels


def compute_tied_timestamps(vcb: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for source, frame in vcb.groupby("time_source", sort=True):
        multiplicities = frame.groupby("timestamp_local", sort=False).size()
        tied = multiplicities.loc[multiplicities.gt(1)]
        rows.append(
            {
                "time_source": source,
                "n_rows": int(len(frame)),
                "n_unique_timestamps": int(len(multiplicities)),
                "n_timestamps_shared": int(len(tied)),
                "n_rows_with_tied_timestamp": int(tied.sum()),
                "max_rows_at_same_timestamp": int(tied.max()) if len(tied) else 1,
            }
        )
    return pd.DataFrame(rows)


def compute_interpolation_runs(vcb: pd.DataFrame) -> pd.DataFrame:
    runs: list[dict[str, object]] = []
    for day, frame in vcb.groupby("transaction_date", sort=True):
        ordered = frame.sort_values("stt_num", kind="stable").reset_index(drop=True)
        if ordered["stt_num"].duplicated().any():
            raise ValueError(f"Duplicate VCB STT on statement date {day}.")
        current_start: int | None = None
        current_end: int | None = None
        current_length = 0

        def finish() -> None:
            nonlocal current_start, current_end, current_length
            if current_length:
                runs.append(
                    {
                        "statement_date": str(day),
                        "start_stt": int(current_start),
                        "end_stt": int(current_end),
                        "run_length_rows": current_length,
                    }
                )
            current_start = None
            current_end = None
            current_length = 0

        for index, row in ordered.iterrows():
            is_interp = row["time_source"] == "interp"
            is_contiguous = (
                index > 0
                and int(row["stt_num"]) == int(ordered.iloc[index - 1]["stt_num"]) + 1
            )
            if not is_interp or (current_length and not is_contiguous):
                finish()
            if is_interp:
                if current_start is None:
                    current_start = int(row["stt_num"])
                current_end = int(row["stt_num"])
                current_length += 1
        finish()
    return pd.DataFrame(
        runs, columns=["statement_date", "start_stt", "end_stt", "run_length_rows"]
    )


def summarize_interpolation_runs(runs: pd.DataFrame, vcb: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for day in sorted(vcb["transaction_date"].unique()):
        lengths = runs.loc[runs["statement_date"].eq(str(day)), "run_length_rows"]
        rows.append(
            {
                "statement_date": str(day),
                "n_runs": int(len(lengths)),
                "run_length_median_rows": float(lengths.median()) if len(lengths) else np.nan,
                "run_length_p95_rows": float(lengths.quantile(0.95)) if len(lengths) else np.nan,
                "run_length_max_rows": int(lengths.max()) if len(lengths) else 0,
            }
        )
    return pd.DataFrame(rows)


def compute_tail_hours(vcb: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for event_date in ("2024-09-13", "2024-09-14"):
        for hour in TAIL_HOURS:
            frame = vcb.loc[
                vcb["timestamp_local"].dt.strftime("%Y-%m-%d").eq(event_date)
                & vcb["transaction_date"].eq(event_date)
                & vcb["timestamp_local"].dt.hour.eq(hour)
            ]
            rows.append(
                {
                    "event_date_from_t_est": event_date,
                    "hour_local": hour,
                    "rows": int(len(frame)),
                    "positive_amount_transactions": int(frame["amount_numeric"].gt(0).sum()),
                    "total_amount_vnd": int(frame["amount_numeric"].sum(skipna=True)),
                }
            )
    return pd.DataFrame(rows)


def plot_anchor_density(
    path: Path, density: pd.DataFrame, channels: list[str]
) -> None:
    days = sorted(density["statement_date"].unique())
    fig, axes = plt.subplots(
        1 + len(days), 1, figsize=(12, 4 + 4 * len(days)), sharex=True, squeeze=False
    )
    axes = axes[:, 0]
    colors = plt.get_cmap("tab10").colors
    for day in days:
        subset = density.loc[density["statement_date"].eq(day)]
        axes[0].plot(
            subset["hour_local"],
            subset["anchor_share_pct"],
            marker="o",
            linewidth=1.5,
            label=day,
        )
    axes[0].set_ylabel("Tỷ lệ mốc F1/F2 (%)")
    axes[0].set_title("Mật độ giờ thật và cơ cấu kênh theo giờ VCB")
    axes[0].set_ylim(0, 100)
    axes[0].legend(title="Ngày sao kê")
    axes[0].grid(alpha=0.25)

    for axis, day in zip(axes[1:], days):
        subset = density.loc[density["statement_date"].eq(day)].sort_values("hour_local")
        shares = []
        for channel in channels:
            safe = re.sub(r"[^A-Za-z0-9]+", "_", channel).strip("_").lower()
            shares.append(subset[f"channel_share_pct__{safe}"].to_numpy(dtype=float))
        axis.stackplot(
            subset["hour_local"].to_numpy(dtype=int),
            shares,
            labels=channels,
            colors=[colors[index % len(colors)] for index in range(len(channels))],
            alpha=0.85,
        )
        axis.set_ylabel(f"{day}\nKênh (%)")
        axis.set_ylim(0, 100)
        axis.grid(axis="y", alpha=0.2)
    axes[-1].set_xlabel("Giờ trong ngày theo `t_est` (UTC+7)")
    axes[-1].set_xticks(range(24))
    axes[-1].legend(
        title="Kênh",
        bbox_to_anchor=(1.01, 1),
        loc="upper left",
    )
    fig.tight_layout()
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def write_series_markdown(path: Path, name: str, series: pd.DataFrame) -> None:
    path.write_text(series_markdown(name, series), encoding="utf-8")


def write_hourly_markdown(path: Path, density: pd.DataFrame, channels: list[str]) -> None:
    channel_columns = []
    for channel in channels:
        safe = re.sub(r"[^A-Za-z0-9]+", "_", channel).strip("_").lower()
        channel_columns.append(f"channel_share_pct__{safe}")
    columns = [
        "statement_date",
        "hour_local",
        "n_rows",
        "n_anchor_rows",
        "n_F1_anchors",
        "n_F2_anchors",
        "anchor_share_pct",
        "n_anchor_intervals",
        "gap_rows_median",
        "gap_rows_p95",
        "gap_rows_max",
        "gap_seconds_median",
        "gap_seconds_p95",
        "gap_seconds_max",
        *channel_columns,
    ]
    path.write_text(
        "# Mật độ mốc giờ theo giờ VCB\n\n"
        "Ngày là ngày sao kê `transaction_date`; giờ và giờ của mốc là giờ trong "
        "`t_est` theo UTC+7. Khoảng cách mốc được tính giữa hai mốc F1/F2 liên tiếp "
        "theo STT; giây là trị tuyệt đối của chênh lệch thời gian và khoảng được "
        "gán cho giờ của mốc đứng sau theo STT. Tỷ trọng kênh tính trên mọi dòng "
        "có `t_est` trong ngày sao kê × giờ.\n\n"
        + dataframe_markdown(density[columns])
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from ch4_common.io import configure_utf8_console, read_csv, sha256_file
    from ch4_common.seeds import load_seed

    configure_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", default="outputs/ch4/4_1/features.csv")
    parser.add_argument("--settings", default="config/settings.yaml")
    parser.add_argument(
        "--time-coverage",
        default="ch3_eda/outputs/tables/t3_2_time_coverage.csv",
    )
    parser.add_argument(
        "--interpolation-summary",
        default="outputs/ch4/4_1/t4_1_interpolation_by_day.csv",
    )
    parser.add_argument(
        "--bank-comparison",
        default="ch3_eda/outputs/tables/t3_6_bank_comparison.csv",
    )
    parser.add_argument("--start", type=parse_iso_date, default=date(2024, 9, 13))
    parser.add_argument("--end", type=parse_iso_date, default=date(2024, 9, 14))
    parser.add_argument("--out", default="outputs/ch4/4_2/17_build_series")
    args = parser.parse_args()

    if args.end < args.start:
        raise ValueError("--end must be on or after --start.")
    input_paths = {
        "features": resolve_path(args.features),
        "settings": resolve_path(args.settings),
        "time_coverage": resolve_path(args.time_coverage),
        "interpolation_summary": resolve_path(args.interpolation_summary),
        "bank_comparison": resolve_path(args.bank_comparison),
    }
    out = resolve_path(args.out)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite existing output directory: {out}")
    seed = load_seed(input_paths["settings"])

    features = read_csv(input_paths["features"], dtype=str, keep_default_na=False)
    require_columns(
        features,
        {
            "row_id",
            "cohort",
            "bank",
            "stt",
            "transaction_date",
            "t_est",
            "time_source",
            "time_truth_available",
            "channel",
            "amount",
        },
        "features",
    )
    if features["row_id"].duplicated().any():
        raise ValueError("features contains duplicate row_id values.")
    features["truth"] = parse_truth_column(features["time_truth_available"])
    features["stt_num"] = pd.to_numeric(features["stt"], errors="coerce").astype("Int64")
    relevant = features["cohort"].isin({"A", "B1"})
    if features.loc[relevant, "stt_num"].isna().any():
        raise ValueError("A cohort A/B1 row has a missing or invalid STT.")
    features["timestamp"] = pd.to_datetime(features["t_est"], errors="coerce")
    features["timestamp_local"] = features["timestamp"].dt.tz_localize(LOCAL_TZ)
    features["amount_numeric"] = pd.to_numeric(features["amount"], errors="coerce")
    if (
        relevant & features["truth"] & features["timestamp_local"].isna()
    ).any():
        raise ValueError("A cohort A/B1 time_truth_available row has no parseable t_est.")

    vcb_all = features.loc[features["cohort"].eq("A")].copy()
    if vcb_all.empty:
        raise ValueError("features contains no cohort A (VCB) rows.")
    if vcb_all["timestamp_local"].isna().any():
        raise ValueError("VCB rows must all have a parseable t_est.")
    if vcb_all["transaction_date"].eq("").any():
        raise ValueError("VCB rows have missing statement dates.")
    all_vcb_dates = set(vcb_all["transaction_date"].astype(str))
    selected_date_strings = {
        day.isoformat()
        for day in pd.date_range(args.start, args.end, freq="D").date
    }
    vcb = vcb_all.loc[
        vcb_all["transaction_date"].isin(selected_date_strings)
    ].copy()
    if vcb.empty:
        raise ValueError("No VCB rows fall in the requested statement-date window.")
    selected_dates = sorted(set(vcb["transaction_date"].astype(str)))
    if selected_dates != sorted(all_vcb_dates & selected_date_strings):
        raise AssertionError("VCB statement-date selection did not match --start/--end.")

    b1_all = features.loc[features["cohort"].eq("B1")].copy()
    if b1_all.empty:
        raise ValueError("features contains no cohort B1 rows.")
    b1_true = b1_all.loc[b1_all["truth"]].copy()
    if b1_true.empty:
        raise ValueError("B1 has no rows with time_truth_available=True.")
    if b1_true["timestamp_local"].isna().any():
        raise ValueError("A B1 true-time row has no parseable t_est.")

    vcb_time_sources = set(vcb["time_source"].astype(str))
    if not vcb_time_sources.issubset({"F1", "F2", "interp"}):
        raise ValueError(f"Unexpected VCB time_source values: {sorted(vcb_time_sources)}")
    if not set(vcb.loc[vcb["truth"], "time_source"]).issubset({"F1", "F2"}):
        raise ValueError("VCB true-time rows must use F1 or F2.")

    # Bins are based on decoded local time; selection is by inclusive statement dates.
    main_axis_1m = bin_axis(vcb, "1min")
    main_axis_5m = bin_axis(vcb, "5min")
    vcb_secondary = vcb.loc[vcb["truth"]].copy()
    series_specs = {
        "series_vcb_main": vcb,
        "series_vcb_secondary": vcb_secondary,
        "series_b1_true": b1_true,
    }
    series_tables: dict[str, dict[str, pd.DataFrame]] = {}
    for name, frame in series_specs.items():
        series_tables[name] = {}
        for label, frequency in (("1min", "1min"), ("5min", "5min")):
            axis = (
                main_axis_1m
                if name.startswith("series_vcb") and label == "1min"
                else main_axis_5m
                if name.startswith("series_vcb")
                else None
            )
            series_tables[name][label] = build_series(frame, frequency, axis=axis)

    interpolation = compute_interpolation_by_day(vcb)
    existing_interpolation = read_csv(
        input_paths["interpolation_summary"], dtype=str, keep_default_na=False
    )
    interpolation_matches = compare_interpolation_summary(
        interpolation, existing_interpolation
    )
    if set(selected_dates) == all_vcb_dates and not interpolation_matches:
        raise AssertionError(
            "Daily interpolation counts do not match t4_1_interpolation_by_day.csv."
        )

    coverage = read_csv(input_paths["time_coverage"], dtype=str, keep_default_na=False)
    require_columns(
        coverage, {"cohort", "time_source", "rows"}, "time coverage"
    )
    coverage_a = coverage.loc[coverage["cohort"].eq("A")].copy()
    coverage_a["rows"] = pd.to_numeric(coverage_a["rows"], errors="raise").astype("int64")
    coverage_matches = False
    if set(selected_dates) == all_vcb_dates:
        expected_source_counts = (
            coverage_a.groupby("time_source")["rows"].sum().astype("int64").to_dict()
        )
        actual_source_counts = (
            vcb.groupby("time_source").size().astype("int64").to_dict()
        )
        coverage_matches = expected_source_counts == actual_source_counts
        if not coverage_matches:
            raise AssertionError(
                "VCB time-source counts do not match t3_2_time_coverage.csv: "
                f"features={actual_source_counts}, table={expected_source_counts}."
            )

    bank_comparison = read_csv(
        input_paths["bank_comparison"], dtype=str, keep_default_na=False
    )
    require_columns(
        bank_comparison,
        {"cohort", "bank", "rows", "incoming_total_vnd"},
        "bank comparison",
    )
    benchmark_row = bank_comparison.loc[
        bank_comparison["cohort"].eq("A")
        & bank_comparison["bank"].eq("Vietcombank")
    ]
    if len(benchmark_row) != 1:
        raise ValueError("Expected one cohort A / Vietcombank row in t3_6.")
    benchmark_rows = int(pd.to_numeric(benchmark_row.iloc[0]["rows"], errors="raise"))
    benchmark_amount = int(
        round(pd.to_numeric(benchmark_row.iloc[0]["incoming_total_vnd"], errors="raise"))
    )
    vcb_count = int(len(vcb))
    vcb_amount = int(round(vcb["amount_numeric"].sum(skipna=True)))
    selected_all_vcb = set(selected_dates) == all_vcb_dates
    if selected_all_vcb and vcb_count != benchmark_rows:
        raise AssertionError(
            f"VCB selected row count {vcb_count} does not match t3_6 rows {benchmark_rows}."
        )
    if selected_all_vcb and vcb_amount != benchmark_amount:
        raise AssertionError(
            f"VCB amount {vcb_amount} does not match t3_6 incoming total {benchmark_amount}."
        )

    density, channels = compute_anchor_density(vcb)
    ties = compute_tied_timestamps(vcb)
    interpolation_runs = compute_interpolation_runs(vcb)
    interpolation_run_summary = summarize_interpolation_runs(interpolation_runs, vcb)
    tail_hours = compute_tail_hours(vcb)

    event_date_counts = (
        vcb.assign(event_date=vcb["timestamp_local"].dt.strftime("%Y-%m-%d"))
        .groupby("event_date")
        .size()
        .astype("int64")
        .to_dict()
    )
    statement_event_date_mismatch = int(
        vcb["timestamp_local"].dt.strftime("%Y-%m-%d").ne(vcb["transaction_date"]).sum()
    )
    amount_missing_vcb = int(vcb["amount_numeric"].isna().sum())
    amount_missing_b1_true = int(b1_true["amount_numeric"].isna().sum())
    validation_rows = [
        {
            "check": "series_vcb_main_count",
            "actual": int(series_tables["series_vcb_main"]["1min"]["count"].sum()),
            "expected": vcb_count,
            "status": (
                "đạt"
                if int(series_tables["series_vcb_main"]["1min"]["count"].sum()) == vcb_count
                else "không đạt"
            ),
        },
        {
            "check": "series_vcb_secondary_count",
            "actual": int(series_tables["series_vcb_secondary"]["1min"]["count"].sum()),
            "expected": int(vcb["truth"].sum()),
            "status": (
                "đạt"
                if int(series_tables["series_vcb_secondary"]["1min"]["count"].sum())
                == int(vcb["truth"].sum())
                else "không đạt"
            ),
        },
        {
            "check": "series_b1_true_count",
            "actual": int(series_tables["series_b1_true"]["1min"]["count"].sum()),
            "expected": int(len(b1_true)),
            "status": (
                "đạt"
                if int(series_tables["series_b1_true"]["1min"]["count"].sum())
                == len(b1_true)
                else "không đạt"
            ),
        },
        {
            "check": "VCB_amount_matches_t3_6",
            "actual": vcb_amount,
            "expected": benchmark_amount,
            "status": (
                "đạt"
                if selected_all_vcb and vcb_amount == benchmark_amount
                else "không so sánh toàn bảng"
                if not selected_all_vcb
                else "không đạt"
            ),
        },
        {
            "check": "VCB_time_source_counts_match_t3_2",
            "actual": json.dumps(
                vcb.groupby("time_source").size().astype("int64").to_dict(),
                ensure_ascii=False,
                sort_keys=True,
            ),
            "expected": (
                json.dumps(expected_source_counts, ensure_ascii=False, sort_keys=True)
                if set(selected_dates) == all_vcb_dates
                else "Chỉ so sánh khi cửa sổ gồm toàn bộ ngày VCB"
            ),
            "status": (
                "đạt"
                if coverage_matches
                else "không so sánh toàn bảng"
                if not selected_all_vcb
                else "không đạt"
            ),
        },
        {
            "check": "interpolation_by_day_matches_t4_1",
            "actual": interpolation_matches,
            "expected": True,
            "status": (
                "đạt"
                if interpolation_matches
                else "không so sánh toàn bảng"
                if not selected_all_vcb
                else "không đạt"
            ),
        },
        {
            "check": "VCB_rows_with_event_date_different_from_statement_date",
            "actual": statement_event_date_mismatch,
            "expected": "mô tả ranh giới ngày",
            "status": "thông tin",
        },
        {
            "check": "VCB_rows_with_missing_amount",
            "actual": amount_missing_vcb,
            "expected": 0,
            "status": "đạt" if amount_missing_vcb == 0 else "cảnh báo",
        },
        {
            "check": "B1_true_rows_with_missing_amount",
            "actual": amount_missing_b1_true,
            "expected": 0,
            "status": "đạt" if amount_missing_b1_true == 0 else "cảnh báo",
        },
    ]
    validation = pd.DataFrame(validation_rows)
    failed = validation["status"].eq("không đạt")
    if failed.any():
        raise AssertionError(
            "A validation failed: "
            + ", ".join(validation.loc[failed, "check"].astype(str))
        )

    output_files: dict[str, Path] = {}
    for series_name, variants in series_tables.items():
        for resolution, frame in variants.items():
            base = f"{series_name}_{resolution}"
            output_files[f"{base}_csv"] = out / f"{base}.csv"
            output_files[f"{base}_md"] = out / f"{base}.md"
    for name in (
        "t4_2_anchor_density_by_hour",
        "t4_2_interp_run_lengths",
        "t4_2_interpolation_by_day",
        "t4_2_timestamp_ties",
        "t4_2_tail_hours",
        "t4_2_series_validation",
    ):
        output_files[f"{name}_csv"] = out / f"{name}.csv"
        output_files[f"{name}_md"] = out / f"{name}.md"
    output_files["figure"] = out / "f4_2_anchor_density.png"
    output_files["metadata"] = out / "run_metadata.json"

    out.mkdir(parents=True, exist_ok=False)
    for series_name, variants in series_tables.items():
        for resolution, frame in variants.items():
            base = f"{series_name}_{resolution}"
            frame.to_csv(output_files[f"{base}_csv"], index=False, encoding="utf-8-sig")
            write_series_markdown(
                output_files[f"{base}_md"], base, frame
            )

    density.to_csv(
        output_files["t4_2_anchor_density_by_hour_csv"],
        index=False,
        encoding="utf-8-sig",
    )
    write_hourly_markdown(
        output_files["t4_2_anchor_density_by_hour_md"], density, channels
    )
    interpolation_runs.to_csv(
        output_files["t4_2_interp_run_lengths_csv"],
        index=False,
        encoding="utf-8-sig",
    )
    run_md = [
        "# Độ dài các đoạn nội suy liên tiếp VCB",
        "",
        "CSV liệt kê từng đoạn theo STT; bảng dưới tóm tắt theo ngày sao kê.",
        "",
        dataframe_markdown(interpolation_run_summary),
        "",
    ]
    output_files["t4_2_interp_run_lengths_md"].write_text(
        "\n".join(run_md), encoding="utf-8"
    )
    interpolation.to_csv(
        output_files["t4_2_interpolation_by_day_csv"],
        index=False,
        encoding="utf-8-sig",
    )
    output_files["t4_2_interpolation_by_day_md"].write_text(
        "# Tỷ lệ nội suy theo ngày sao kê VCB\n\n"
        + dataframe_markdown(interpolation)
        + "\n",
        encoding="utf-8",
    )
    ties.to_csv(
        output_files["t4_2_timestamp_ties_csv"], index=False, encoding="utf-8-sig"
    )
    output_files["t4_2_timestamp_ties_md"].write_text(
        "# Đồng điểm `t_est` VCB theo nguồn giờ\n\n"
        "Một dòng được tính là đồng điểm nếu `t_est` của nó trùng chính xác với "
        "ít nhất một dòng khác trong cùng cửa sổ VCB; nhóm theo `time_source`.\n\n"
        + dataframe_markdown(ties)
        + "\n",
        encoding="utf-8",
    )
    tail_hours.to_csv(
        output_files["t4_2_tail_hours_csv"], index=False, encoding="utf-8-sig"
    )
    output_files["t4_2_tail_hours_md"].write_text(
        "# Sáu giờ cuối theo ngày lịch của `t_est`\n\n"
        "Bảng so sánh giờ 18–23 theo ngày lịch của `t_est` (UTC+7), chỉ gồm các "
        "dòng có ngày sao kê trùng ngày lịch để không ghép giao dịch qua ranh giới "
        "ngày.\n\n"
        + dataframe_markdown(tail_hours)
        + "\n",
        encoding="utf-8",
    )
    validation.to_csv(
        output_files["t4_2_series_validation_csv"],
        index=False,
        encoding="utf-8-sig",
    )
    output_files["t4_2_series_validation_md"].write_text(
        "# Nghiệm thu chuỗi thời gian\n\n"
        + dataframe_markdown(validation)
        + "\n",
        encoding="utf-8",
    )
    plot_anchor_density(output_files["figure"], density, channels)

    import matplotlib as mpl

    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "parameters": {
            **vars(args),
            "start": args.start.isoformat(),
            "end": args.end.isoformat(),
        },
        "seed": seed,
        "python_version": sys.version.split()[0],
        "library_versions": {
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "matplotlib": mpl.__version__,
        },
        "time_semantics": {
            "selection": "inclusive transaction_date (statement date) from --start through --end",
            "binning": "local t_est timestamp, UTC+07:00",
            "end_boundary": "the complete --end date is included",
            "vcb_statement_dates": sorted(all_vcb_dates),
            "selected_statement_dates": selected_dates,
            "excluded_statement_dates": sorted(all_vcb_dates - set(selected_dates)),
            "selected_vcb_rows_outside_statement_date_by_event_date": statement_event_date_mismatch,
            "event_date_counts_from_t_est": event_date_counts,
        },
        "method": {
            "series_vcb_main": "all selected VCB rows with t_est",
            "series_vcb_secondary": "selected VCB rows with time_truth_available=True",
            "series_b1_true": "all B1 rows with time_truth_available=True; all 167 missing rows excluded",
            "anchor_density": (
                "F1/F2 anchors; consecutive anchors ordered by STT; row gap is STT delta; "
                "time gap is absolute seconds and assigned to the later-by-STT anchor hour"
            ),
            "timestamp_ties": "VCB only, exact t_est equality, grouped by time_source",
            "interpolation_run_lengths": (
                "contiguous interp rows by original STT within each statement date"
            ),
            "tail_hours": (
                "event-time dates 2024-09-13 and 2024-09-14; hours 18 through 23 "
                "using local t_est, restricted to rows whose statement date equals event date"
            ),
        },
        "summary": {
            "vcb_rows_selected": vcb_count,
            "vcb_true_time_rows_selected": int(vcb["truth"].sum()),
            "vcb_F1_rows_selected": int(vcb["time_source"].eq("F1").sum()),
            "vcb_F2_rows_selected": int(vcb["time_source"].eq("F2").sum()),
            "vcb_interpolated_rows_selected": int(vcb["time_source"].eq("interp").sum()),
            "vcb_amount_vnd_selected": vcb_amount,
            "vcb_amount_matches_t3_6": bool(selected_all_vcb and vcb_amount == benchmark_amount),
            "b1_rows_total": int(len(b1_all)),
            "b1_rows_true_time": int(len(b1_true)),
            "b1_missing_rows_excluded": int((~b1_all["truth"]).sum()),
            "b1_true_rows_with_missing_amount": amount_missing_b1_true,
            "time_source_counts_match_t3_2": coverage_matches,
            "interpolation_by_day_matches_t4_1": interpolation_matches,
        },
        "sha256_inputs": {
            name: sha256_file(path) for name, path in input_paths.items()
        },
        "sha256_outputs": {
            str(path.resolve()): sha256_file(path)
            for name, path in output_files.items()
            if name != "metadata"
        },
    }
    output_files["metadata"].write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print("VCB statement-date window:", args.start.isoformat(), "to", args.end.isoformat(), "(inclusive)")
    print("Selected VCB rows:", vcb_count, "| true-time:", int(vcb["truth"].sum()), "| interpolated:", int(vcb["time_source"].eq("interp").sum()))
    print("VCB amount:", vcb_amount, "VND | t3_6 match:", metadata["summary"]["vcb_amount_matches_t3_6"])
    print("Selected VCB rows whose event date differs from statement date:", statement_event_date_mismatch)
    print("B1 true-time rows:", len(b1_true), "| missing excluded:", int((~b1_all["truth"]).sum()))
    print("Anchor density by statement date/hour:")
    print(density[["statement_date", "hour_local", "n_rows", "n_anchor_rows", "n_F1_anchors", "n_F2_anchors", "anchor_share_pct"]].to_string(index=False))
    print("Tail-hour counts:")
    print(tail_hours.to_string(index=False))
    print(f"Outputs: {out}")


if __name__ == "__main__":
    main()
