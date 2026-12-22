#!/usr/bin/env python3
"""Compare B1 statement order with observed transaction times."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scipy
from scipy.stats import kendalltau, spearmanr

ROOT = Path(__file__).resolve().parents[1]
LOCAL_WINDOW = 51
SOURCES_WITH_TRUE_TIME = {"true", "F1", "F2"}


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


def describe_direction(rho: float) -> str:
    if not np.isfinite(rho) or rho == 0:
        return "không xác định"
    return "tăng theo STT" if rho > 0 else "giảm theo STT"


def format_number(value: object, decimals: int = 4) -> str:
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


def dataframe_markdown(frame: pd.DataFrame) -> str:
    if frame.empty:
        return "_Không có dòng._"
    headers = [str(column) for column in frame.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in frame.itertuples(index=False, name=None):
        lines.append(
            "| " + " | ".join(format_number(value) for value in row) + " |"
        )
    return "\n".join(lines)


def analyze_group(
    group_id: str,
    bank: str,
    scope: str,
    frame: pd.DataFrame,
) -> tuple[dict[str, object], list[float], list[dict[str, object]]]:
    ordered = frame.sort_values("stt_num", kind="stable").reset_index(drop=True).copy()
    if ordered["stt_num"].duplicated().any():
        duplicates = ordered.loc[ordered["stt_num"].duplicated(), "stt_num"].head(10).tolist()
        raise ValueError(f"{group_id} has duplicate STT values: {duplicates}")

    truth = ordered["truth"].to_numpy(dtype=bool)
    times = ordered["timestamp_seconds"].to_numpy(dtype=float)
    stt = ordered["stt_num"].to_numpy(dtype=np.int64)
    observed_times = times[truth]
    observed_stt = stt[truth]
    if len(observed_times) < 2:
        raise ValueError(f"{group_id} has fewer than two rows with true time.")

    rho = float(spearmanr(observed_stt, observed_times).statistic)
    tau = float(kendalltau(observed_stt, observed_times).statistic)
    direction = describe_direction(rho)

    local_times = pd.Series(np.where(truth, times, np.nan))
    local_median = local_times.rolling(
        window=LOCAL_WINDOW, center=True, min_periods=1
    ).median().to_numpy(dtype=float)
    deviations = np.abs(times[truth] - local_median[truth])
    if not len(deviations) or not np.isfinite(deviations).all():
        raise ValueError(f"{group_id} has invalid local-deviation values.")

    pair_is_adjacent = (
        (np.diff(stt) == 1) & truth[:-1] & truth[1:]
    )
    signed_time_change = np.diff(times)
    if rho > 0:
        pair_violates = signed_time_change < 0
    elif rho < 0:
        pair_violates = signed_time_change > 0
    else:
        pair_violates = np.zeros_like(pair_is_adjacent, dtype=bool)
    violations = pair_is_adjacent & pair_violates

    runs: list[dict[str, object]] = []
    current_start: int | None = None
    current_end: int | None = None
    current_length = 0

    def finish_run() -> None:
        nonlocal current_start, current_end, current_length
        if current_length:
            runs.append(
                {
                    "group_id": group_id,
                    "bank": bank,
                    "scope": scope,
                    "start_stt": int(current_start),
                    "end_stt": int(current_end),
                    "run_length_pairs": current_length,
                }
            )
        current_start = None
        current_end = None
        current_length = 0

    for index in range(len(pair_is_adjacent)):
        if not pair_is_adjacent[index]:
            finish_run()
        elif violations[index]:
            if current_start is None:
                current_start = int(stt[index])
            current_end = int(stt[index + 1])
            current_length += 1
        else:
            finish_run()
    finish_run()

    adjacent_count = int(pair_is_adjacent.sum())
    violation_count = int(violations.sum())
    row: dict[str, object] = {
        "group_id": group_id,
        "bank": bank,
        "scope": scope,
        "n_rows": int(len(ordered)),
        "n_time_truth_rows": int(truth.sum()),
        "direction_by_spearman": direction,
        "spearman_rho": rho,
        "kendall_tau": tau,
        "n_adjacent_truth_pairs": adjacent_count,
        "n_adjacent_violations": violation_count,
        "adjacent_violation_pct": (
            violation_count / adjacent_count * 100 if adjacent_count else np.nan
        ),
        "local_window_rows": LOCAL_WINDOW,
        "local_deviation_median_seconds": float(np.median(deviations)),
        "local_deviation_p95_seconds": float(np.quantile(deviations, 0.95)),
        "local_deviation_max_seconds": float(np.max(deviations)),
        "n_violation_runs": len(runs),
    }
    row["one_minute_verdict"] = (
        "đạt" if row["local_deviation_p95_seconds"] <= 30 else "không đạt"
    )
    row["five_minute_verdict"] = (
        "đạt" if row["local_deviation_p95_seconds"] <= 150 else "không đạt"
    )
    return row, deviations.tolist(), runs


def build_bank_summary(
    group_results: pd.DataFrame,
    jitter_by_bank: dict[str, list[float]],
) -> pd.DataFrame:
    rows = []
    for bank, groups in group_results.loc[
        group_results["scope"].eq("B1")
    ].groupby("bank", sort=True):
        directions = sorted(set(groups["direction_by_spearman"].astype(str)))
        jitter = np.asarray(jitter_by_bank[bank], dtype=float)
        total_pairs = int(groups["n_adjacent_truth_pairs"].sum())
        total_violations = int(groups["n_adjacent_violations"].sum())
        rows.append(
            {
                "bank": bank,
                "n_independent_streams": int(len(groups)),
                "direction_by_spearman": (
                    directions[0] if len(directions) == 1 else "hỗn hợp"
                ),
                "spearman_rho_median": float(groups["spearman_rho"].median()),
                "spearman_rho_min": float(groups["spearman_rho"].min()),
                "spearman_rho_max": float(groups["spearman_rho"].max()),
                "kendall_tau_median": float(groups["kendall_tau"].median()),
                "kendall_tau_min": float(groups["kendall_tau"].min()),
                "kendall_tau_max": float(groups["kendall_tau"].max()),
                "n_adjacent_truth_pairs": total_pairs,
                "n_adjacent_violations": total_violations,
                "adjacent_violation_pct": (
                    total_violations / total_pairs * 100 if total_pairs else np.nan
                ),
                "local_deviation_median_seconds": float(np.median(jitter)),
                "local_deviation_p95_seconds": float(
                    groups["local_deviation_p95_seconds"].max()
                ),
                "local_deviation_p95_pooled_seconds": float(
                    np.quantile(jitter, 0.95)
                ),
                "local_deviation_max_seconds": float(np.max(jitter)),
                "one_minute_verdict": (
                    "đạt"
                    if groups["one_minute_verdict"].eq("đạt").all()
                    else "không đạt"
                ),
                "five_minute_verdict": (
                    "đạt"
                    if groups["five_minute_verdict"].eq("đạt").all()
                    else "không đạt"
                ),
            }
        )
    return pd.DataFrame(rows)


def write_markdown(
    path: Path,
    group_results: pd.DataFrame,
    bank_summary: pd.DataFrame,
    run_distribution: pd.DataFrame,
    seed: int,
) -> None:
    lines = [
        "# Kiểm tra thứ tự dòng B1 và VCB",
        "",
        "B1 chỉ dùng các dòng `time_truth_available=True`; 167 dòng `missing` bị loại "
        "khỏi mọi chỉ số. Các dòng vẫn giữ STT gốc. Dữ liệu BIDV/Vietinbank được tách "
        "theo chuỗi nguồn độc lập vì STT có thể khởi động lại giữa các bản sao kê. "
        "Từng ngày VCB được tính riêng trên các mốc F1/F2.",
        "",
        f"- Cửa sổ cục bộ: {LOCAL_WINDOW} vị trí dòng gốc, tâm tại dòng đang xét; "
        "trung vị chỉ dùng giờ thật có trong cửa sổ.",
        "- Cặp liền kề chỉ được tính khi hai STT gốc liên tiếp và cả hai dòng có giờ thật. "
        "Một bước vi phạm là giảm giờ nếu Spearman dương, hoặc tăng giờ nếu Spearman âm.",
        "- Độ lệch cục bộ là trị tuyệt đối của hiệu giữa giờ thật và trung vị cục bộ.",
        "- Ngưỡng quyết định định trước: đạt ô 1 phút nếu P95 ≤ 30 giây; đạt ô 5 phút "
        "nếu P95 ≤ 150 giây. Kết luận tổng hợp theo ngân hàng là đạt khi mọi chuỗi "
        "nguồn độc lập của ngân hàng đều đạt.",
        "- VCB F1/F2 là mẫu chọn theo kênh; BIDV và Vietinbank khác ngân hàng/ngày, "
        "nên kết quả của họ chỉ là bằng chứng gián tiếp cho giả định ở VCB.",
        f"- Seed trong metadata: {seed}; không có lấy mẫu ngẫu nhiên.",
        "",
        "## Kết quả theo chuỗi nguồn / ngày",
        "",
        dataframe_markdown(group_results),
        "",
        "## Kết quả tổng hợp theo ngân hàng B1",
        "",
        "Spearman và Kendall được báo cáo theo từng chuỗi độc lập ở bảng trên; "
        "bảng này tóm tắt phân bố các tương quan giữa chuỗi và gộp cặp kề. "
        "`local_deviation_p95_seconds` là P95 lớn nhất trong các chuỗi độc lập "
        "của ngân hàng; P95 gộp được ghi riêng để không che khuất một chuỗi ngắn.",
        "",
        dataframe_markdown(bank_summary),
        "",
        "## Phân bố độ dài các đoạn vi phạm liên tiếp",
        "",
        "Độ dài tính theo số cặp STT liền kề liên tiếp bị vi phạm; đoạn bị ngắt bởi "
        "một cặp không vi phạm hoặc một khoảng trống STT.",
        "",
        dataframe_markdown(run_distribution),
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from ch4_common.io import configure_utf8_console, read_csv, sha256_file
    from ch4_common.seeds import load_seed
    from ch4_common.time import seconds_between

    configure_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", default="outputs/ch4/4_1/features.csv")
    parser.add_argument("--settings", default="config/settings.yaml")
    parser.add_argument("--out", default="outputs/ch4/4_2/16_b1_order_check")
    args = parser.parse_args()

    input_paths = {
        "features": resolve_path(args.features),
        "settings": resolve_path(args.settings),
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
    has_time = features["timestamp"].notna()
    if (relevant & features["truth"] & ~has_time).any():
        raise ValueError("A cohort A/B1 time_truth_available row has no parseable t_est.")
    timestamp_origin = features.loc[has_time, "timestamp"].min()
    features["timestamp_seconds"] = seconds_between(
        features["timestamp"], timestamp_origin
    ).to_numpy(dtype=float)

    b1 = features.loc[features["cohort"].eq("B1")].copy()
    if b1.empty:
        raise ValueError("features contains no cohort B1 rows.")
    b1["source_family"] = b1["row_id"].map(source_family)
    b1_families = (
        b1[["bank", "source_family"]]
        .drop_duplicates()
        .sort_values(["bank", "source_family"], kind="stable")
    )
    stream_labels: dict[tuple[str, str], str] = {}
    for bank, family_rows in b1_families.groupby("bank", sort=True):
        for index, family in enumerate(family_rows["source_family"].tolist(), start=1):
            stream_labels[(bank, family)] = f"{bank}_stream_{index:02d}"

    groups: list[tuple[str, str, str, pd.DataFrame]] = []
    for (bank, family), frame in b1.groupby(["bank", "source_family"], sort=True):
        groups.append(
            (stream_labels[(bank, family)], str(bank), "B1", frame.copy())
        )

    vcb = features.loc[features["cohort"].eq("A")].copy()
    if vcb.empty:
        raise ValueError("features contains no cohort A (VCB) rows.")
    vcb_sources = set(vcb["time_source"].astype(str))
    if not vcb_sources.issubset({"F1", "F2", "interp"}):
        raise ValueError(f"Unexpected VCB time_source values: {sorted(vcb_sources)}")
    vcb_truth_sources = set(vcb.loc[vcb["truth"], "time_source"].astype(str))
    if not vcb_truth_sources.issubset({"F1", "F2"}):
        raise ValueError("VCB true-time rows must be sourced from F1 or F2.")
    if vcb["transaction_date"].eq("").any():
        raise ValueError("VCB has missing transaction_date values.")
    for day, frame in vcb.groupby("transaction_date", sort=True):
        groups.append(
            (f"VCB_{day}", "VCB", f"VCB statement date {day}", frame.copy())
        )

    result_rows: list[dict[str, object]] = []
    run_rows: list[dict[str, object]] = []
    jitter_by_bank: dict[str, list[float]] = {}
    plot_groups: dict[str, list[float]] = {}
    for group_id, bank, scope, frame in groups:
        row, deviations, runs = analyze_group(group_id, bank, scope, frame)
        result_rows.append(row)
        run_rows.extend(runs)
        plot_groups.setdefault(bank, []).extend(deviations)
        if scope == "B1":
            jitter_by_bank.setdefault(bank, []).extend(deviations)
        else:
            plot_groups.setdefault(group_id.replace("VCB_", "VCB "), []).extend(deviations)

    group_results = pd.DataFrame(result_rows)
    bank_summary = build_bank_summary(group_results, jitter_by_bank)
    if run_rows:
        run_events = pd.DataFrame(run_rows)
        run_distribution = (
            run_events.groupby(
                ["group_id", "bank", "scope", "run_length_pairs"], sort=True
            )
            .size()
            .rename("n_runs")
            .reset_index()
        )
    else:
        run_events = pd.DataFrame(
            columns=[
                "group_id",
                "bank",
                "scope",
                "start_stt",
                "end_stt",
                "run_length_pairs",
            ]
        )
        run_distribution = pd.DataFrame(
            columns=["group_id", "bank", "scope", "run_length_pairs", "n_runs"]
        )

    output_files = {
        "group_csv": out / "t4_2_b1_order_check.csv",
        "group_md": out / "t4_2_b1_order_check.md",
        "bank_csv": out / "t4_2_b1_order_bank_summary.csv",
        "bank_md": out / "t4_2_b1_order_bank_summary.md",
        "distribution_csv": out / "t4_2_b1_order_violation_run_lengths.csv",
        "distribution_md": out / "t4_2_b1_order_violation_run_lengths.md",
        "figure": out / "f4_2_b1_order_jitter.png",
        "metadata": out / "run_metadata.json",
    }

    out.mkdir(parents=True, exist_ok=False)
    group_results.to_csv(output_files["group_csv"], index=False, encoding="utf-8-sig")
    bank_summary.to_csv(output_files["bank_csv"], index=False, encoding="utf-8-sig")
    run_distribution.to_csv(
        output_files["distribution_csv"], index=False, encoding="utf-8-sig"
    )
    write_markdown(
        output_files["group_md"],
        group_results,
        bank_summary,
        run_distribution,
        seed,
    )
    output_files["bank_md"].write_text(
        "# Tổng hợp theo ngân hàng B1\n\n"
        "Chỉ số tương quan chi tiết theo chuỗi nguồn nằm trong "
        "`t4_2_b1_order_check.md`.\n\n"
        + dataframe_markdown(bank_summary)
        + "\n",
        encoding="utf-8",
    )
    output_files["distribution_md"].write_text(
        "# Phân bố độ dài đoạn vi phạm\n\n"
        + dataframe_markdown(run_distribution)
        + "\n",
        encoding="utf-8",
    )

    plot_order = [
        label
        for label in ["BIDV", "Vietinbank", "VCB 2024-09-13", "VCB 2024-09-14"]
        if label in plot_groups
    ]
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.boxplot(
        [plot_groups[label] for label in plot_order],
        tick_labels=plot_order,
        whis=(5, 95),
        showfliers=False,
        patch_artist=True,
        boxprops={"facecolor": "#9ecae1", "alpha": 0.75},
        medianprops={"color": "#b22222", "linewidth": 1.5},
    )
    ax.set_yscale("symlog", linthresh=1)
    ax.set_ylabel("Độ lệch cục bộ tuyệt đối (giây; trục symlog)")
    ax.set_xlabel("Ngân hàng / ngày sao kê")
    ax.set_title(f"Độ lệch giờ thật so với trung vị {LOCAL_WINDOW} dòng lân cận")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(output_files["figure"], dpi=200, bbox_inches="tight")
    plt.close(fig)

    import matplotlib as mpl

    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "parameters": vars(args),
        "seed": seed,
        "python_version": sys.version.split()[0],
        "library_versions": {
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "matplotlib": mpl.__version__,
        },
        "method": {
            "local_window_rows": LOCAL_WINDOW,
            "local_window_definition": (
                "centered rolling window over original transaction rows; "
                "unavailable times remain NaN and do not shift STT positions"
            ),
            "adjacency": (
                "only pairs with consecutive original STT and true times on both rows"
            ),
            "bank_verdict": "all independent source streams must meet the P95 threshold",
            "vcb_sample_note": "F1/F2 anchors are a channel-selected sample",
        },
        "stream_labels": {
            label: {"bank": bank, "source_family": family}
            for (bank, family), label in stream_labels.items()
        },
        "row_counts": {
            "B1_total": int(len(b1)),
            "B1_time_truth": int(b1["truth"].sum()),
            "B1_missing_excluded": int((~b1["truth"]).sum()),
            "VCB_total": int(len(vcb)),
            "VCB_F1_F2_time_truth": int(vcb["truth"].sum()),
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

    print("B1: dùng", metadata["row_counts"]["B1_time_truth"], "dòng giờ thật; loại", metadata["row_counts"]["B1_missing_excluded"], "dòng missing.")
    print("Kết luận theo ngân hàng:")
    print(bank_summary[["bank", "one_minute_verdict", "five_minute_verdict"]].to_string(index=False))
    print("Kết quả theo chuỗi:")
    print(group_results[["group_id", "direction_by_spearman", "spearman_rho", "kendall_tau", "local_deviation_p95_seconds", "one_minute_verdict", "five_minute_verdict"]].to_string(index=False))
    print(f"Outputs: {out}")


if __name__ == "__main__":
    main()
