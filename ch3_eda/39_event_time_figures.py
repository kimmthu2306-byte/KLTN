#!/usr/bin/env python3
"""Create supplemental event-time figures and a VCB date-alignment table."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd

from ch3_eda import config
from ch3_eda.utils.plotting import setup_style

COHORTS = ("A", "B1", "C")
SOURCES_A = ("F1", "F2", "interp")
SOURCE_COLORS = {"F1": "#1f77b4", "F2": "#ff7f0e", "interp": "#7f7f7f"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_columns(table: pd.DataFrame, required: set[str], path: Path) -> None:
    missing = required.difference(table.columns)
    if missing:
        raise ValueError(f"{path} is missing required columns: {sorted(missing)}")


def format_count(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def create_daily_figure(daily: pd.DataFrame, output: Path) -> dict[str, int]:
    require_columns(
        daily,
        {"cohort", "event_date", "rows", "incoming_vnd"},
        Path("t3_2_daily_by_event_time.csv"),
    )
    daily = daily.copy()
    daily["event_date"] = pd.to_datetime(daily["event_date"], errors="raise")
    daily["rows"] = pd.to_numeric(daily["rows"], errors="raise")
    counts = (
        daily.groupby(["cohort", "event_date"], as_index=False)["rows"]
        .sum()
        .sort_values(["cohort", "event_date"])
    )
    totals = {}
    fig, axes = plt.subplots(3, 1, figsize=(11, 10), constrained_layout=True)
    for ax, cohort in zip(axes, COHORTS):
        group = counts.loc[counts["cohort"].eq(cohort)]
        if group.empty:
            raise ValueError(f"No daily event-time rows for cohort {cohort}.")
        cohort_total = int(group["rows"].sum())
        totals[cohort] = cohort_total
        ax.bar(group["event_date"], group["rows"], width=0.8, color="#4c78a8")
        ax.set_title(f"Nhóm {cohort} (n={format_count(cohort_total)})", loc="left")
        ax.set_ylabel("Số giao dịch")
        ax.grid(axis="y")
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=7))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
        ax.tick_params(axis="x", rotation=0)
        ax.set_axisbelow(True)
    axes[-1].set_xlabel("Ngày giải mã theo event_time (2024)")
    fig.suptitle("Số giao dịch theo ngày giải mã", fontsize=15)
    fig.savefig(output, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return totals


def create_hourly_source_figure(hourly: pd.DataFrame, output: Path) -> dict[str, int]:
    require_columns(
        hourly,
        {"cohort", "hour", "time_source", "rows"},
        Path("t3_2_hourly_all.csv"),
    )
    group = hourly.loc[hourly["cohort"].eq("A")].copy()
    group["hour"] = pd.to_numeric(group["hour"], errors="raise").astype(int)
    group["rows"] = pd.to_numeric(group["rows"], errors="raise")
    unexpected_sources = set(group["time_source"].dropna()).difference(SOURCES_A)
    if unexpected_sources:
        raise ValueError(f"Unexpected time sources in cohort A: {sorted(unexpected_sources)}")
    if set(group["hour"]) != set(range(24)):
        raise ValueError("The hourly source table for cohort A does not cover hours 0–23.")

    pivot = (
        group.pivot_table(
            index="hour",
            columns="time_source",
            values="rows",
            aggfunc="sum",
            fill_value=0,
        )
        .reindex(index=range(24), columns=SOURCES_A, fill_value=0)
    )
    totals = {source: int(pivot[source].sum()) for source in SOURCES_A}
    fig, ax = plt.subplots(figsize=(11, 6), constrained_layout=True)
    bottom = pd.Series(0, index=pivot.index, dtype="int64")
    for source in SOURCES_A:
        values = pivot[source]
        ax.bar(
            pivot.index,
            values,
            bottom=bottom,
            color=SOURCE_COLORS[source],
            label=source,
            width=0.85,
        )
        bottom = bottom.add(values, fill_value=0)
    ax.set_xticks(range(24))
    ax.set_xlabel("Giờ trong ngày theo event_time")
    ax.set_ylabel("Số giao dịch")
    ax.set_title("Nhóm A: số giao dịch theo giờ và nguồn thời gian")
    ax.legend(title="Nguồn giờ")
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    fig.savefig(output, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return totals


def create_continuous_series_figure(hourly_series: pd.DataFrame, output: Path) -> dict[str, int]:
    require_columns(
        hourly_series,
        {"cohort", "event_time", "rows"},
        Path("t3_2_hour_by_date.csv"),
    )
    hourly_series = hourly_series.copy()
    hourly_series["event_time"] = pd.to_datetime(hourly_series["event_time"], errors="raise")
    hourly_series["rows"] = pd.to_numeric(hourly_series["rows"], errors="raise")
    totals = {}
    fig, axes = plt.subplots(3, 1, figsize=(13, 10), constrained_layout=True)
    for ax, cohort in zip(axes, COHORTS):
        group = hourly_series.loc[hourly_series["cohort"].eq(cohort)]
        if group.empty:
            raise ValueError(f"No hourly event-time rows for cohort {cohort}.")
        observed = group.groupby("event_time")["rows"].sum().sort_index()
        timeline = pd.date_range(
            start=observed.index.min().floor("h"),
            end=observed.index.max().floor("h"),
            freq="h",
        )
        continuous = observed.reindex(timeline, fill_value=0)
        totals[cohort] = int(continuous.sum())
        ax.plot(continuous.index, continuous.values, color="#4c78a8", linewidth=1.1)
        ax.set_title(f"Nhóm {cohort} (n={format_count(totals[cohort])})", loc="left")
        ax.set_ylabel("Số giao dịch/giờ")
        ax.grid(axis="y")
        ax.set_axisbelow(True)
    axes[-1].set_xlabel("Thời điểm giải mã (event_time; các giờ trống được điền 0)")
    fig.suptitle("Chuỗi giao dịch theo giờ trên trục thời gian liên tục", fontsize=15)
    fig.savefig(output, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return totals


def create_date_alignment_table(
    analysis_path: Path,
    daily_event: pd.DataFrame,
    output_csv: Path,
    output_md: Path,
) -> dict[str, int]:
    required = {"cohort", "transaction_date", "event_time", "amount_in"}
    table = pd.read_csv(
        analysis_path,
        usecols=lambda column: column in required,
        encoding="utf-8-sig",
        low_memory=False,
        thousands=",",
    )
    require_columns(table, required, analysis_path)
    amount = pd.to_numeric(table["amount_in"], errors="coerce")
    invalid_amount = table["amount_in"].notna() & amount.isna()
    if invalid_amount.any():
        raise ValueError(f"{int(invalid_amount.sum())} non-empty amount_in values are not numeric.")

    eligible = table.loc[
        table["cohort"].eq("A") & amount.gt(0) & table["event_time"].notna()
    ].copy()
    if eligible.empty:
        raise ValueError("No positive, timestamped incoming transactions in cohort A.")
    statement_dates = pd.to_datetime(eligible["transaction_date"], errors="coerce")
    event_times = pd.to_datetime(eligible["event_time"], errors="coerce")
    if statement_dates.isna().any() or event_times.isna().any():
        raise ValueError("Eligible cohort-A rows contain unparseable statement/event dates.")
    eligible["statement_date"] = statement_dates.dt.normalize()
    eligible["event_date"] = event_times.dt.normalize()

    statement_counts = eligible.groupby("statement_date").size().rename("statement_date_rows")
    event_counts = eligible.groupby("event_date").size().rename("event_date_rows")
    all_dates = statement_counts.index.union(event_counts.index).sort_values()
    result = pd.DataFrame(index=all_dates)
    result.index.name = "date"
    result["statement_date_rows"] = statement_counts.reindex(all_dates, fill_value=0).astype(int)
    result["event_date_rows"] = event_counts.reindex(all_dates, fill_value=0).astype(int)
    result["event_minus_statement_rows"] = (
        result["event_date_rows"] - result["statement_date_rows"]
    )
    result = result.reset_index()

    table_event_counts = (
        daily_event.loc[daily_event["cohort"].eq("A")]
        .assign(event_date=lambda frame: pd.to_datetime(frame["event_date"], errors="raise"))
        .groupby("event_date")["rows"]
        .sum()
        .sort_index()
    )
    calculated_event_counts = (
        eligible.groupby("event_date").size().sort_index().astype("int64")
    )
    if not table_event_counts.astype("int64").equals(calculated_event_counts):
        raise AssertionError(
            "The event-date counts from the canonical analysis table do not match "
            "t3_2_daily_by_event_time.csv."
        )
    if int(result["statement_date_rows"].sum()) != len(eligible):
        raise AssertionError("Statement-date counts do not match the eligible row count.")
    if int(result["event_date_rows"].sum()) != len(eligible):
        raise AssertionError("Event-date counts do not match the eligible row count.")

    result.to_csv(output_csv, index=False, encoding="utf-8-sig")
    lines = [
        "# Nhóm A: số giao dịch theo ngày sao kê và ngày giải mã",
        "",
        "Mẫu gồm giao dịch có `amount_in > 0` và có `event_time` trong nhóm A. "
        "Hai cột dùng cùng một tập giao dịch; ngày giải mã được lấy từ ngày của `event_time`.",
        "",
        "| Ngày | Theo ngày sao kê | Theo ngày giải mã | Chênh lệch (giải mã − sao kê) |",
        "| --- | ---: | ---: | ---: |",
    ]
    for row in result.to_dict("records"):
        date_label = pd.Timestamp(row["date"]).strftime("%d/%m/%Y")
        difference = int(row["event_minus_statement_rows"])
        lines.append(
            f"| {date_label} | {format_count(row['statement_date_rows'])} | "
            f"{format_count(row['event_date_rows'])} | "
            f"{difference:+,}".replace(",", ".") + " |"
        )
    totals = {
        "eligible_rows": int(len(eligible)),
        "statement_date_rows": int(result["statement_date_rows"].sum()),
        "event_date_rows": int(result["event_date_rows"].sum()),
    }
    lines.extend(
        [
            f"| **Tổng** | **{format_count(totals['statement_date_rows'])}** | "
            f"**{format_count(totals['event_date_rows'])}** | **0** |",
            "",
            "Bảng nội bộ mang mã `t3_8` vì `t3_6_bank_comparison` và `t3_7_amount_threshold_shares` "
            "đã tồn tại; có thể đánh số lại theo thứ tự cuối cùng trong luận văn.",
            "",
        ]
    )
    output_md.write_text("\n".join(lines), encoding="utf-8")
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--daily-event-time",
        type=Path,
        default=config.TABLES_DIR / "t3_2_daily_by_event_time.csv",
    )
    parser.add_argument(
        "--hourly-all",
        type=Path,
        default=config.TABLES_DIR / "t3_2_hourly_all.csv",
    )
    parser.add_argument(
        "--hourly-by-date",
        type=Path,
        default=config.TABLES_DIR / "t3_2_hour_by_date.csv",
    )
    parser.add_argument(
        "--analysis-table",
        type=Path,
        default=config.ANALYSIS_TABLE_PATH,
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=config.OUTPUTS_DIR / "event_time_figures_v1",
    )
    args = parser.parse_args()

    args.out_dir = args.out_dir.resolve()
    if args.out_dir.exists():
        sys.exit(f"Output directory already exists; refusing to overwrite: {args.out_dir}")
    input_paths = [
        args.daily_event_time.resolve(),
        args.hourly_all.resolve(),
        args.hourly_by_date.resolve(),
        args.analysis_table.resolve(),
    ]
    missing = [path for path in input_paths if not path.is_file()]
    if missing:
        sys.exit("Missing input file(s):\n  " + "\n  ".join(str(path) for path in missing))

    daily = pd.read_csv(input_paths[0], encoding="utf-8-sig")
    hourly = pd.read_csv(input_paths[1], encoding="utf-8-sig")
    hourly_by_date = pd.read_csv(input_paths[2], encoding="utf-8-sig")
    require_columns(daily, {"cohort", "event_date", "rows", "incoming_vnd"}, input_paths[0])
    require_columns(hourly, {"cohort", "hour", "time_source", "rows"}, input_paths[1])
    require_columns(hourly_by_date, {"cohort", "event_time", "rows"}, input_paths[2])

    figures_dir = args.out_dir / "figures"
    tables_dir = args.out_dir / "tables"
    logs_dir = args.out_dir / "logs"
    for directory in (figures_dir, tables_dir, logs_dir):
        directory.mkdir(parents=True, exist_ok=False)

    setup_style()
    figure_outputs = {
        "daily": figures_dir / "f3_2_daily_event_time_transaction_counts.png",
        "hourly_source": figures_dir / "f3_3_A_hourly_counts_by_time_source.png",
        "continuous": figures_dir / "f3_4_hourly_event_time_series.png",
    }
    if any(path.exists() for path in figure_outputs.values()):
        raise FileExistsError("One or more figure output files already exist.")

    daily_totals = create_daily_figure(daily, figure_outputs["daily"])
    hourly_source_totals = create_hourly_source_figure(hourly, figure_outputs["hourly_source"])
    series_totals = create_continuous_series_figure(hourly_by_date, figure_outputs["continuous"])
    table_csv = tables_dir / "t3_8_A_statement_vs_event_date.csv"
    table_md = tables_dir / "t3_8_A_statement_vs_event_date.md"
    table_totals = create_date_alignment_table(
        input_paths[3],
        daily,
        table_csv,
        table_md,
    )
    if table_totals["eligible_rows"] != 591_495:
        raise AssertionError(
            f"Expected 591,495 eligible cohort-A rows, got {table_totals['eligible_rows']:,}."
        )

    output_paths = [*figure_outputs.values(), table_csv, table_md]
    metadata = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "parameters": {
            "daily_event_time": str(input_paths[0]),
            "hourly_all": str(input_paths[1]),
            "hourly_by_date": str(input_paths[2]),
            "analysis_table": str(input_paths[3]),
            "out_dir": str(args.out_dir),
            "event_overlays": "not applied; no event schedule was present",
        },
        "inputs": {
            str(path): {"sha256": sha256(path), "bytes": path.stat().st_size}
            for path in input_paths
        },
        "outputs": {
            str(path): {"sha256": sha256(path), "bytes": path.stat().st_size}
            for path in output_paths
        },
        "validation": {
            "daily_rows_by_cohort": daily_totals,
            "hourly_source_rows_A": hourly_source_totals,
            "continuous_series_rows_by_cohort": series_totals,
            "date_alignment": table_totals,
            "source_csv_rows": {
                "daily_event_time": int(len(daily)),
                "hourly_all": int(len(hourly)),
                "hourly_by_date": int(len(hourly_by_date)),
            },
        },
        "versions": {
            "python": platform.python_version(),
            "pandas": pd.__version__,
            "matplotlib": plt.matplotlib.__version__,
        },
    }
    metadata_path = logs_dir / "run_metadata.json"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    print("Decoded-date transaction counts:", daily_totals)
    print("Cohort A counts by time source:", hourly_source_totals)
    print("Continuous hourly-series totals:", series_totals)
    print("Cohort A date-alignment totals:", table_totals)
    for path in output_paths:
        print(f"Wrote {path}")
    print(f"Wrote {metadata_path}")


if __name__ == "__main__":
    main()
