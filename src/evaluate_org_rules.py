"""Evaluate organization-keyword rules against manual sender_type labels."""
import argparse
import json
import math
import sys
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def wilson_ci(successes: int, total: int) -> tuple[float, float]:
    if total == 0:
        return (float("nan"), float("nan"))
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return ((center - spread) / denominator, (center + spread) / denominator)


def fmt(value: float) -> str:
    return f"{value:.3f}".replace(".", ",")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        default="data/labeling/org_rule_candidates_v2_manual_filled.csv",
    )
    parser.add_argument(
        "--json-out",
        default="reports/org_rule_precision.json",
    )
    parser.add_argument(
        "--md-out",
        default="reports/org_rule_precision.md",
    )
    args = parser.parse_args()

    data = pd.read_csv(
        args.input,
        encoding="utf-8-sig",
        dtype=str,
        keep_default_na=False,
    )
    required = {
        "content_id",
        "matched_rules",
        "rule_candidate",
        "manual_sender_type",
        "review_status",
    }
    missing = required - set(data.columns)
    if missing:
        raise SystemExit(f"Thiếu cột: {sorted(missing)}")

    eligible = data[
        data["manual_sender_type"].str.strip().ne("")
        & data["review_status"].str.strip().ne("needs_review")
    ].copy()
    valid_labels = {"ca_nhan", "gia_dinh_nhom", "to_chuc", "khong_ro"}
    invalid = sorted(set(eligible["manual_sender_type"]) - valid_labels)
    if invalid:
        raise SystemExit(f"Nhãn không hợp lệ: {invalid}")

    eligible["manual_sender_type"] = eligible["manual_sender_type"].str.strip()
    eligible["rule_candidate"] = eligible["rule_candidate"].str.strip()

    rules = sorted({
        rule
        for matched in eligible["matched_rules"].str.split("|")
        for rule in matched
        if rule
    })

    results = []
    for rule in rules:
        matched = eligible["matched_rules"].str.split("|").apply(
            lambda values: rule in values
        )
        selected = eligible[matched]
        predicted_positive = selected["rule_candidate"].eq("to_chuc")
        gold_positive = selected["manual_sender_type"].eq("to_chuc")
        tp = int((predicted_positive & gold_positive).sum())
        fp = int((predicted_positive & ~gold_positive).sum())
        total = tp + fp
        precision = tp / total if total else float("nan")
        lo, hi = wilson_ci(tp, total)
        results.append({
            "rule": rule,
            "n": int(len(selected)),
            "tp": tp,
            "fp": fp,
            "precision": float(precision),
            "precision_ci95_wilson": [float(lo), float(hi)],
        })

    payload = {
        "n_rows": int(len(eligible)),
        "n_unreviewed": int(
            data["review_status"].str.strip().eq("needs_review").sum()
        ),
        "n_rules": len(results),
        "results": results,
    }

    json_path = Path(args.json_out)
    md_path = Path(args.md_out)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        "# Precision luật từ khóa cho `sender_type`",
        "",
        f"Số mẫu hợp lệ: {len(eligible)}. "
        f"Mục cần rà soát: {payload['n_unreviewed']}.",
        "",
        "| Từ khóa | n mẫu chứa từ khóa | TP | FP | Precision | 95% CI Wilson |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for result in results:
        lo, hi = result["precision_ci95_wilson"]
        lines.append(
            f"| {result['rule']} | {result['n']} | {result['tp']} | "
            f"{result['fp']} | {fmt(result['precision'])} | "
            f"{fmt(lo)}–{fmt(hi)} |"
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")

    print("\n".join(lines))
    print(f"\nĐã ghi {json_path} và {md_path}")


if __name__ == "__main__":
    main()
