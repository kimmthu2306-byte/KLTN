#!/usr/bin/env python3
"""Summarize positive incoming-amount shares at fixed inclusive thresholds."""

from __future__ import annotations

import sys

import pandas as pd

from ch3_eda import config
from ch3_eda.utils.io import load_analysis_table

THRESHOLDS = (1_000_000, 10_000_000, 100_000_000, 1_000_000_000)
OUTPUT_STEM = "t3_7_amount_threshold_shares"


def format_vietnamese_percent(value: float) -> str:
    return f"{value:.3f}".replace(".", ",")


def main() -> None:
    csv_path = config.TABLES_DIR / f"{OUTPUT_STEM}.csv"
    markdown_path = config.TABLES_DIR / f"{OUTPUT_STEM}.md"
    existing = [path for path in (csv_path, markdown_path) if path.exists()]
    if existing:
        sys.exit(
            "Refusing to overwrite existing output file(s):\n  "
            + "\n  ".join(str(path) for path in existing)
        )

    table = load_analysis_table()
    table["amount_in"] = pd.to_numeric(table["amount_in"], errors="coerce")
    positive = table.loc[table["amount_in"].gt(0)].copy()
    if positive.empty:
        raise ValueError("No positive incoming transactions in the analysis table.")

    rows = []
    for cohort in ("A", "B1", "C"):
        amounts = positive.loc[positive["cohort"].eq(cohort), "amount_in"]
        if amounts.empty:
            raise ValueError(f"No positive incoming transactions for cohort {cohort}.")
        row = {
            "cohort": cohort,
            "positive_transactions_n": int(len(amounts)),
        }
        for threshold in THRESHOLDS:
            count = int(amounts.ge(threshold).sum())
            row[f"n_ge_{threshold}_vnd"] = count
            row[f"pct_ge_{threshold}_vnd"] = count / len(amounts) * 100
        rows.append(row)

    result = pd.DataFrame(rows)
    if int(result["positive_transactions_n"].sum()) != len(positive):
        raise AssertionError("Cohort denominators do not add up to all positive transactions.")

    config.TABLES_DIR.mkdir(parents=True, exist_ok=True)
    result.to_csv(csv_path, index=False, encoding="utf-8-sig")

    columns = [
        ("cohort", "Nhóm"),
        ("positive_transactions_n", "N giao dịch > 0"),
        ("pct_ge_1000000_vnd", "≥ 1.000.000 VND (%)"),
        ("pct_ge_10000000_vnd", "≥ 10.000.000 VND (%)"),
        ("pct_ge_100000000_vnd", "≥ 100.000.000 VND (%)"),
        ("pct_ge_1000000000_vnd", "≥ 1.000.000.000 VND (%)"),
        ("n_ge_100000000_vnd", "Số giao dịch ≥ 100.000.000 VND"),
    ]
    lines = [
        "# Tỷ lệ giao dịch có số tiền không nhỏ hơn ngưỡng",
        "",
        "Mẫu số là số giao dịch có `amount_in > 0` trong từng cohort. "
        "Cả bốn ngưỡng đều dùng phép so sánh bao gồm ngưỡng (`amount_in >= threshold`).",
        "",
        "| " + " | ".join(label for _, label in columns) + " |",
        "| " + " | ".join("---:" if index else "---" for index, _ in enumerate(columns)) + " |",
    ]
    for row in result.to_dict("records"):
        values = []
        for key, _label in columns:
            value = row[key]
            if key.startswith("pct_"):
                rendered = format_vietnamese_percent(float(value))
            elif key == "cohort":
                rendered = str(value)
            else:
                rendered = f"{int(value):,}".replace(",", ".")
            values.append(rendered)
        lines.append("| " + " | ".join(values) + " |")
    lines.extend(
        [
            "",
            "Các tỷ lệ trong bảng được làm tròn đến 0,001 điểm phần trăm; CSV lưu giá trị đầy đủ.",
            "",
        ]
    )
    markdown_path.write_text("\n".join(lines), encoding="utf-8")

    print(result.to_string(index=False))
    print(f"Wrote {csv_path}")
    print(f"Wrote {markdown_path}")


if __name__ == "__main__":
    main()
