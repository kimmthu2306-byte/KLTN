#!/usr/bin/env python3
"""Plot positive incoming amounts by cohort and report tail/round-amount statistics."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
COHORTS = ("A", "B1", "C")
ROUND_AMOUNTS = (100_000, 200_000, 500_000, 1_000_000)
COLORS = {"A": "#1f77b4", "B1": "#ff7f0e", "C": "#2ca02c"}


def load_amounts(path: Path, group_col: str, amount_col: str) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Input CSV not found: {path}")
    frame = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    missing = {group_col, amount_col} - set(frame.columns)
    if missing:
        raise ValueError(f"Missing columns {sorted(missing)}; found {list(frame.columns)}")

    raw_amounts = frame[amount_col]
    amounts = pd.to_numeric(raw_amounts, errors="coerce")
    invalid = raw_amounts.notna() & raw_amounts.astype(str).str.strip().ne("") & amounts.isna()
    if invalid.any():
        raise ValueError(
            f"{int(invalid.sum()):,} non-empty values in {amount_col!r} are not numeric."
        )
    finite = amounts.notna() & np.isfinite(amounts)
    if (amounts.notna() & ~np.isfinite(amounts)).any():
        raise ValueError(f"{amount_col!r} contains non-finite numeric values.")

    frame = frame.loc[finite].copy()
    frame[group_col] = frame[group_col].astype("string").str.strip()
    if frame[group_col].isna().any() or frame[group_col].eq("").any():
        raise ValueError(f"{group_col!r} contains missing or empty group values.")
    frame[amount_col] = amounts.loc[finite].astype("float64")
    frame = frame.loc[frame[amount_col].gt(0)].copy()
    if frame.empty:
        raise ValueError("No positive finite amounts remain after filtering.")
    return frame


def build_stats(frame: pd.DataFrame, group_col: str, amount_col: str) -> pd.DataFrame:
    observed_groups = set(frame[group_col].astype(str))
    groups = [cohort for cohort in COHORTS if cohort in observed_groups]
    groups.extend(sorted(observed_groups - set(groups)))
    rows = []
    for group in groups:
        amounts = frame.loc[frame[group_col].eq(group), amount_col].to_numpy(dtype=float)
        total = float(amounts.sum())
        top_n = max(1, math.ceil(len(amounts) * 0.01))
        top_sum = float(np.partition(amounts, len(amounts) - top_n)[-top_n:].sum())
        row = {
            "nhom": group,
            "n_giao_dich_duong": int(len(amounts)),
            "nho_nhat_vnd": float(amounts.min()),
            "lon_nhat_vnd": float(amounts.max()),
            "n_duoi_1000_vnd": int(np.count_nonzero(amounts < 1_000)),
            "top_1pct_n": int(top_n),
            "ty_trong_top_1pct_lon_nhat": top_sum / total,
        }
        for amount in ROUND_AMOUNTS:
            row[f"ty_le_dung_{amount}_vnd"] = float(np.mean(amounts == amount))
        row["ty_le_tai_bon_muc_tron"] = float(
            np.isin(amounts, ROUND_AMOUNTS).mean()
        )
        rows.append(row)
    return pd.DataFrame(rows)


def make_histogram(
    frame: pd.DataFrame,
    group_col: str,
    amount_col: str,
    bins_per_decade: int,
    output: Path,
) -> None:
    all_amounts = frame[amount_col].to_numpy(dtype=float)
    lower_exp = math.floor(math.log10(float(all_amounts.min())))
    upper_exp = math.ceil(math.log10(float(all_amounts.max())))
    if upper_exp <= lower_exp:
        upper_exp = lower_exp + 1
    bin_count = max(1, (upper_exp - lower_exp) * bins_per_decade)
    edges = np.logspace(lower_exp, upper_exp, bin_count + 1)

    fig, ax = plt.subplots(figsize=(9, 5.5))
    minimum_positive_share = 1.0
    observed_groups = set(frame[group_col].astype(str))
    groups = [cohort for cohort in COHORTS if cohort in observed_groups]
    groups.extend(sorted(observed_groups - set(groups)))
    histograms = []
    for group in groups:
        amounts = frame.loc[frame[group_col].eq(group), amount_col].to_numpy(dtype=float)
        counts, _ = np.histogram(amounts, bins=edges)
        shares = counts.astype(float) / len(amounts)
        positive = shares[shares > 0]
        if positive.size:
            minimum_positive_share = min(minimum_positive_share, float(positive.min()))
        histograms.append((group, shares))

    for group, shares in histograms:
        ax.stairs(
            shares,
            edges,
            color=COLORS.get(group),
            linewidth=1.8,
            label=group,
        )
    for amount in ROUND_AMOUNTS:
        ax.axvline(amount, color="grey", linewidth=0.8, linestyle=":")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_ylim(bottom=minimum_positive_share / 2)
    ax.set_xlabel("Số tiền vào (đồng, thang log)")
    ax.set_ylabel("Tỷ lệ giao dịch trong mỗi khoảng (thang log)")
    ax.set_title("Phân phối số tiền vào theo nhóm")
    ax.legend(title="Nhóm")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(output, dpi=200, bbox_inches="tight")
    plt.close(fig)


def make_ccdf(
    frame: pd.DataFrame,
    group_col: str,
    amount_col: str,
    output: Path,
) -> None:
    observed_groups = set(frame[group_col].astype(str))
    groups = [cohort for cohort in COHORTS if cohort in observed_groups]
    groups.extend(sorted(observed_groups - set(groups)))

    fig, ax = plt.subplots(figsize=(9, 5.5))
    for group in groups:
        amounts = frame.loc[frame[group_col].eq(group), amount_col].to_numpy(dtype=float)
        values, counts = np.unique(amounts, return_counts=True)
        survival = np.cumsum(counts[::-1])[::-1] / len(amounts)
        ax.step(
            values,
            survival,
            where="post",
            color=COLORS.get(group),
            linewidth=1.8,
            label=group,
        )
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Số tiền vào x (đồng, thang log)")
    ax.set_ylabel("Tỷ lệ giao dịch có số tiền ≥ x (thang log)")
    ax.set_title("Phân phối bù tích lũy số tiền vào theo nhóm")
    ax.legend(title="Nhóm")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(output, dpi=200, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Long CSV (for example t3_0_analysis_table.csv)")
    parser.add_argument("--group-col", default="cohort")
    parser.add_argument("--amount-col", default="amount_in")
    parser.add_argument(
        "--out-prefix",
        required=True,
        help="Output stem; figures go to its sibling figures/ and stats to tables/.",
    )
    parser.add_argument("--bins-per-decade", type=int, default=6)
    args = parser.parse_args()
    if args.bins_per_decade < 1:
        parser.error("--bins-per-decade must be at least 1")

    input_path = Path(args.input)
    if not input_path.is_absolute():
        input_path = (ROOT / input_path).resolve()
    prefix = Path(args.out_prefix)
    if not prefix.is_absolute():
        prefix = (ROOT / prefix).resolve()
    figures_dir = prefix.parent / "figures"
    tables_dir = prefix.parent / "tables"
    output_paths = {
        "hist": figures_dir / f"{prefix.name}_hist.png",
        "ccdf": figures_dir / f"{prefix.name}_ccdf.png",
        "stats": tables_dir / f"{prefix.name}_stats.csv",
    }
    existing = [path for path in output_paths.values() if path.exists()]
    if existing:
        sys.exit(
            "Refusing to overwrite existing file(s):\n  "
            + "\n  ".join(str(path) for path in existing)
        )

    frame = load_amounts(input_path, args.group_col, args.amount_col)
    stats = build_stats(frame, args.group_col, args.amount_col)
    figures_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    stats.to_csv(output_paths["stats"], index=False, encoding="utf-8-sig")
    make_histogram(
        frame,
        args.group_col,
        args.amount_col,
        args.bins_per_decade,
        output_paths["hist"],
    )
    make_ccdf(frame, args.group_col, args.amount_col, output_paths["ccdf"])
    print(stats.to_string(index=False))
    print("Wrote:")
    for path in output_paths.values():
        print(f"  {path}")


if __name__ == "__main__":
    main()
