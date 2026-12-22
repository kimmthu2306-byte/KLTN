#!/usr/bin/env python3
"""Describe VCB time-source shares by statement date and embedded-time channel."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("true", "F1", "F2", "interp", "missing")
EMBEDDED_TIME_CHANNELS = {"F1", "F2"}
SOURCE_COLORS = {
    "true": "#4C78A8",
    "F1": "#72B7B2",
    "F2": "#F2CF5B",
    "interp": "#E45756",
    "missing": "#B279A2",
}


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def pct(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def write_markdown(
    path: Path,
    shares: pd.DataFrame,
    interpolation: pd.DataFrame,
    no_embedded: pd.DataFrame,
    totals: dict[str, int],
) -> None:
    lines = [
        "# Nguồn thời gian theo kênh — VCB",
        "",
        "Phân tích mô tả trên cohort A (VCB); ngày là ngày sao kê `transaction_date`, "
        "không phải ngày lịch được suy ra từ `t_est`.",
        "",
        "## Tỷ lệ nguồn giờ trong từng ngày × kênh",
        "",
        "| Ngày sao kê | Kênh | Nguồn giờ | Số dòng | Tỷ lệ trong ngày × kênh (%) |",
        "|---|---|---|---:|---:|",
    ]
    for row in shares.itertuples(index=False):
        lines.append(
            f"| {row.day} | {row.channel} | {row.time_source} | {row.rows} | "
            f"{pct(row.pct_within_day_channel)} |"
        )
    lines.extend(
        [
            "",
            "## Nội suy theo ngày sao kê",
            "",
            "| Ngày sao kê | Tổng dòng | Dòng nội suy | Tỷ lệ nội suy (%) |",
            "|---|---:|---:|---:|",
        ]
    )
    for row in interpolation.itertuples(index=False):
        lines.append(
            f"| {row.day} | {row.total_rows} | {row.interp_rows} | "
            f"{pct(row.interp_pct)} |"
        )
    lines.extend(
        [
            "",
            "## Kênh không mang giờ nhúng",
            "",
            "F1 và F2 được nhận diện từ cấu trúc mã giao dịch. Các kênh khác được "
            "xem là không mang giờ nhúng; đây là diễn giải theo quy tắc gán kênh hiện "
            "hữu, không phải phân loại mới.",
            "",
            "| Ngày sao kê | Kênh | Số dòng | Nội suy | Tỷ lệ nội suy (%) |",
            "|---|---|---:|---:|---:|",
        ]
    )
    if no_embedded.empty:
        lines.append("| — | — | 0 | 0 | 0,00 |")
    else:
        for row in no_embedded.itertuples(index=False):
            lines.append(
                f"| {row.day} | {row.channel} | {row.rows} | {row.interp_rows} | "
                f"{pct(row.interp_pct)} |"
            )
    lines.extend(
        [
            "",
            "## Tổng kiểm tra",
            "",
            f"- Tổng dòng VCB: {totals['rows']:,}.",
            f"- Tổng dòng theo `t3_2_time_coverage.csv`: {totals['coverage_rows']:,}; "
            f"khớp theo từng `time_source`: **{totals['coverage_matches']}**.",
            f"- Tổng dòng có `time_source=interp`: {totals['interp_rows']:,} "
            f"({pct(totals['interp_share_pct'])}% toàn cohort A).",
            "- Không thực hiện kiểm định chi-bình phương hoặc báo cáo Cramér's V: "
            "F1/F2 trong `channel` được gán dựa trên việc phát hiện giờ nhúng; "
            "so sánh `channel × time_source` sẽ kiểm định một quan hệ được tạo "
            "một phần bởi chính quy tắc gán nhãn, nên không phải phép kiểm độc lập.",
            "",
            "Tỷ lệ phần trăm nguồn giờ cộng thành 100% trong từng nhóm ngày × kênh "
            "(sai số làm tròn tối đa 0,01 điểm phần trăm).",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", required=True)
    parser.add_argument("--time-coverage", required=True)
    parser.add_argument("--settings", default="config/settings.yaml")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    sys.path.insert(0, str(ROOT / "src"))
    from ch4_common.io import read_csv, sha256_file
    from ch4_common.seeds import load_seed

    input_paths = {
        "features": resolve_path(args.features),
        "time_coverage": resolve_path(args.time_coverage),
        "settings": resolve_path(args.settings),
    }
    out = resolve_path(args.out)
    seed = load_seed(input_paths["settings"])
    features = read_csv(input_paths["features"], dtype=str, keep_default_na=False)
    coverage = read_csv(input_paths["time_coverage"], dtype=str, keep_default_na=False)

    required_features = {
        "cohort",
        "transaction_date",
        "channel",
        "time_source",
        "time_source_raw",
        "t_est",
        "row_id",
    }
    missing_features = required_features - set(features.columns)
    if missing_features:
        raise ValueError(f"features.csv is missing columns: {sorted(missing_features)}")
    missing_coverage = {"cohort", "time_source", "rows"} - set(coverage.columns)
    if missing_coverage:
        raise ValueError(f"Time coverage table is missing columns: {sorted(missing_coverage)}")
    if features["row_id"].duplicated().any():
        raise ValueError("features.csv contains duplicate row_id values.")

    vcb = features.loc[features["cohort"].eq("A")].copy()
    if vcb.empty:
        raise ValueError("features.csv has no cohort A (VCB) rows.")
    if vcb["transaction_date"].eq("").any():
        raise ValueError("VCB feature rows have missing statement dates.")
    if vcb["t_est"].eq("").any():
        raise ValueError("VCB feature rows have missing estimated timestamps.")
    if not vcb["time_source"].isin(SOURCES).all():
        unexpected = sorted(set(vcb["time_source"]) - set(SOURCES))
        raise ValueError(f"VCB rows have unsupported time_source values: {unexpected}")
    if not vcb["time_source"].eq(vcb["time_source_raw"]).all():
        raise ValueError("VCB source values were unexpectedly remapped.")

    expected_coverage = (
        coverage.loc[coverage["cohort"].eq("A")]
        .assign(rows=lambda frame: pd.to_numeric(frame["rows"], errors="raise"))
        .groupby("time_source")["rows"]
        .sum()
        .astype("int64")
        .sort_index()
    )
    actual_coverage = (
        vcb.groupby("time_source")
        .size()
        .astype("int64")
        .sort_index()
    )
    if not actual_coverage.equals(expected_coverage):
        raise ValueError(
            "VCB source totals do not match t3_2_time_coverage.csv: "
            f"features={actual_coverage.to_dict()}, table={expected_coverage.to_dict()}."
        )

    vcb["rows"] = 1
    counts = (
        vcb.groupby(["transaction_date", "channel", "time_source"], sort=True)
        .size()
        .rename("rows")
        .reset_index()
        .rename(columns={"transaction_date": "day"})
    )
    channel_totals = counts.groupby(["day", "channel"])["rows"].transform("sum")
    counts["channel_rows"] = channel_totals.astype("int64")
    counts["pct_within_day_channel"] = (
        counts["rows"] / counts["channel_rows"] * 100
    )
    counts["time_source"] = pd.Categorical(
        counts["time_source"], categories=SOURCES, ordered=True
    )
    counts = counts.sort_values(
        ["day", "channel", "time_source"], kind="stable"
    ).reset_index(drop=True)
    sums = counts.groupby(["day", "channel"], observed=True)[
        "pct_within_day_channel"
    ].sum()
    if not np.allclose(sums.to_numpy(), 100.0, atol=1e-8):
        raise AssertionError("Time-source percentages do not sum to 100% by day and channel.")

    interpolation = (
        vcb.assign(interp=vcb["time_source"].eq("interp").astype("int64"))
        .groupby("transaction_date", sort=True)
        .agg(total_rows=("row_id", "size"), interp_rows=("interp", "sum"))
        .rename_axis("day")
        .reset_index()
    )
    interpolation["interp_pct"] = (
        interpolation["interp_rows"] / interpolation["total_rows"] * 100
    )
    no_embedded = counts.loc[
        ~counts["channel"].isin(EMBEDDED_TIME_CHANNELS)
    ].groupby(["day", "channel"], observed=True, sort=True).agg(
        rows=("rows", "sum"),
        interp_rows=("rows", lambda values: 0),
    )
    if not no_embedded.empty:
        interp_by_channel = (
            vcb.loc[~vcb["channel"].isin(EMBEDDED_TIME_CHANNELS)]
            .assign(interp=vcb["time_source"].eq("interp").astype("int64"))
            .groupby(["transaction_date", "channel"], sort=True)["interp"]
            .sum()
        )
        no_embedded["interp_rows"] = [
            int(interp_by_channel.get((day, channel), 0))
            for day, channel in no_embedded.index
        ]
        no_embedded = no_embedded.reset_index().rename(columns={"transaction_date": "day"})
        no_embedded["interp_pct"] = (
            no_embedded["interp_rows"] / no_embedded["rows"] * 100
        )
    else:
        no_embedded = pd.DataFrame(
            columns=["day", "channel", "rows", "interp_rows", "interp_pct"]
        )

    totals = {
        "rows": int(len(vcb)),
        "coverage_rows": int(expected_coverage.sum()),
        "coverage_matches": True,
        "interp_rows": int(vcb["time_source"].eq("interp").sum()),
        "interp_share_pct": float(vcb["time_source"].eq("interp").mean() * 100),
    }
    table_path = out / "t4_1_time_source_by_channel.csv"
    markdown_path = out / "t4_1_time_source_by_channel.md"
    interpolation_path = out / "t4_1_interpolation_by_day.csv"
    figure_path = out / "f4_1_time_source_share.png"
    metadata_path = out / "run_metadata_15.json"
    target_paths = [
        table_path,
        markdown_path,
        interpolation_path,
        figure_path,
        metadata_path,
    ]
    existing = [path for path in target_paths if path.exists()]
    if existing:
        raise FileExistsError(
            "Refusing to overwrite existing output file(s): "
            + ", ".join(str(path) for path in existing)
        )
    out.mkdir(parents=True, exist_ok=True)

    csv_table = counts.copy()
    csv_table["time_source"] = csv_table["time_source"].astype(str)
    csv_table.to_csv(table_path, index=False, encoding="utf-8-sig")
    interpolation.to_csv(interpolation_path, index=False, encoding="utf-8-sig")
    write_markdown(markdown_path, csv_table, interpolation, no_embedded, totals)

    pivot = (
        counts.pivot_table(
            index=["day", "channel"],
            columns="time_source",
            values="pct_within_day_channel",
            fill_value=0,
            observed=True,
        )
        .reindex(columns=[source for source in SOURCES if source in counts["time_source"].astype(str).unique()], fill_value=0)
    )
    ax = pivot.plot(
        kind="bar",
        stacked=True,
        figsize=(11, 6),
        color=[SOURCE_COLORS[source] for source in pivot.columns],
        width=0.82,
    )
    ax.set_ylabel("Tỷ lệ nguồn giờ trong ngày × kênh (%)")
    ax.set_xlabel("Ngày sao kê × kênh")
    ax.set_ylim(0, 100)
    ax.set_title("VCB: tỷ lệ nguồn thời gian theo ngày và kênh")
    ax.legend(title="Nguồn giờ", bbox_to_anchor=(1.02, 1), loc="upper left")
    ax.grid(axis="y", alpha=0.2)
    plt.tight_layout()
    plt.savefig(figure_path, dpi=200, bbox_inches="tight")
    plt.close()

    import matplotlib as mpl

    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "parameters": vars(args),
        "seed": seed,
        "python_version": sys.version.split()[0],
        "library_versions": {
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "matplotlib": mpl.__version__,
        },
        "scope": "cohort A only (VCB)",
        "day_definition": "transaction_date (statement date), not calendar date derived from t_est",
        "rows": totals,
        "interpolation_by_day": interpolation.to_dict(orient="records"),
        "channels_without_embedded_time": sorted(
            set(vcb["channel"]) - EMBEDDED_TIME_CHANNELS
        ),
        "chi_square_independence": {
            "status": "not_run",
            "degrees_of_freedom": None,
            "cramers_v": None,
            "reason": (
                "F1/F2 channels are assigned using embedded-time formats; "
                "channel and time_source are therefore definitionally dependent."
            ),
        },
        "sha256_inputs": {
            str(path): sha256_file(path) for path in input_paths.values()
        },
        "sha256_outputs": {
            str(path): sha256_file(path)
            for path in [table_path, markdown_path, interpolation_path, figure_path]
        },
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("VCB rows:", totals["rows"])
    print("VCB rows by time_source:", actual_coverage.to_dict())
    print("Interpolation by statement date:")
    print(interpolation.to_string(index=False))
    print("Channels without embedded time:", metadata["channels_without_embedded_time"])
    print(f"Outputs: {out}")


if __name__ == "__main__":
    main()
