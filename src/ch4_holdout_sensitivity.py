#!/usr/bin/env python3
"""Recompute saved-prediction metrics after excluding shared v1 norms.

This script only reads existing labels and prediction files. It does not fit
or run a model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.metrics import (
    accuracy_score,
    cohen_kappa_score,
    f1_score,
    precision_recall_fscore_support,
)


ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("sender_type", "content_type", "nhac_dia_danh")


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found: {path}")
    return pd.read_csv(
        path, dtype=str, keep_default_na=False, encoding="utf-8-sig", low_memory=False
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_v2_to_v1_norms(
    id_map: pd.DataFrame, unique_contents: pd.DataFrame
) -> dict[str, set[str]]:
    required_map = {"content_id", "content_id_v2"}
    required_contents = {"content_id", "norm"}
    if not required_map.issubset(id_map.columns):
        raise ValueError(f"id_map is missing {sorted(required_map - set(id_map.columns))}")
    if not required_contents.issubset(unique_contents.columns):
        raise ValueError(
            "unique_contents is missing "
            f"{sorted(required_contents - set(unique_contents.columns))}"
        )

    norms_by_id = dict(
        zip(unique_contents["content_id"].astype(str), unique_contents["norm"].astype(str))
    )
    missing = sorted(set(id_map["content_id"].astype(str)) - set(norms_by_id))
    if missing:
        raise ValueError(
            f"{len(missing):,} v1 IDs in id_map have no norm in unique_contents; "
            f"examples: {missing[:10]}"
        )

    result: dict[str, set[str]] = {}
    pairs = id_map[["content_id_v2", "content_id"]].drop_duplicates()
    for v2_id, v1_id in pairs.itertuples(index=False, name=None):
        result.setdefault(str(v2_id), set()).add(norms_by_id[str(v1_id)])
    return result


def metric_rows(
    predictions: pd.DataFrame,
    model: str,
    field: str,
    scope: str,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    if predictions.empty:
        raise ValueError(f"No prediction rows for {model}/{field}/{scope}")
    y_true = predictions["gold"].astype(str).to_numpy()
    y_pred = predictions["prediction"].astype(str).to_numpy()
    labels = sorted(set(y_true) | set(y_pred))

    summary = {
        "model": model,
        "field": field,
        "scope": scope,
        "n": int(len(predictions)),
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "cohen_kappa": float(cohen_kappa_score(y_true, y_pred, labels=labels)),
        "macro_f1": float(
            f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)
        ),
    }
    precision, recall, f1_values, support = precision_recall_fscore_support(
        y_true, y_pred, labels=labels, zero_division=0
    )
    per_class = [
        {
            "model": model,
            "field": field,
            "scope": scope,
            "label": label,
            "precision": float(p),
            "recall": float(r),
            "f1": float(f),
            "support": int(n),
        }
        for label, p, r, f, n in zip(labels, precision, recall, f1_values, support)
    ]
    return summary, per_class


def validate_prediction_rows(
    predictions: pd.DataFrame,
    holdout: pd.DataFrame,
    field: str,
    prediction_column: str,
    model: str,
) -> pd.DataFrame:
    required = {"text", "gold", prediction_column}
    if not required.issubset(predictions.columns):
        raise ValueError(
            f"{model} predictions are missing {sorted(required - set(predictions.columns))}"
        )
    if holdout["text"].duplicated().any():
        raise ValueError("Holdout text must be unique to join saved predictions.")
    if predictions["text"].duplicated().any():
        raise ValueError(f"{model} predictions contain duplicate text rows.")
    if set(predictions["text"]) != set(holdout["text"]):
        raise ValueError(
            f"{model} prediction texts do not match the saved holdout for {field}."
        )

    joined = predictions.merge(
        holdout[["content_id", "text", field]],
        on="text",
        how="left",
        validate="one_to_one",
    )
    if joined[field].astype(str).ne(joined["gold"].astype(str)).any():
        raise ValueError(f"{model} saved gold labels do not match {field} in holdout CSV.")
    return pd.DataFrame(
        {
            "content_id": joined["content_id"].astype(str),
            "text": joined["text"].astype(str),
            "gold": joined[field].astype(str),
            "prediction": joined[prediction_column].astype(str),
        }
    )


def format_decimal(value: float) -> str:
    return f"{value:.4f}".replace(".", ",")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", default="data/labeling/hand_eval_v2.csv")
    parser.add_argument("--holdout", default="data/labeling/hand_eval_v2_filled.csv")
    parser.add_argument("--id-map", default="data/labeling/id_map_v1_v2.csv")
    parser.add_argument("--unique-contents", default="reports/contents/unique_contents.csv")
    parser.add_argument(
        "--tfidf-predictions",
        default="holdout_result_v1/holdout_predictions.csv",
    )
    parser.add_argument(
        "--hybrid-predictions",
        default="hybrid_org_rule_result_v1/hybrid_predictions.csv",
    )
    parser.add_argument("--out", default="holdout_sensitivity_v1")
    args = parser.parse_args()

    paths = {
        "dev": resolve_path(args.dev),
        "holdout": resolve_path(args.holdout),
        "id_map": resolve_path(args.id_map),
        "unique_contents": resolve_path(args.unique_contents),
        "tfidf_predictions": resolve_path(args.tfidf_predictions),
        "hybrid_predictions": resolve_path(args.hybrid_predictions),
    }
    out = resolve_path(args.out)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite existing output directory: {out}")

    dev = read_csv(paths["dev"])
    holdout = read_csv(paths["holdout"])
    id_map = read_csv(paths["id_map"])
    unique_contents = read_csv(paths["unique_contents"])
    tfidf_all = read_csv(paths["tfidf_predictions"])
    hybrid_all = read_csv(paths["hybrid_predictions"])

    for name, frame in (("dev", dev), ("holdout", holdout)):
        if not {"content_id", "text"}.issubset(frame.columns):
            raise ValueError(f"{name} must contain content_id and text.")
    missing_fields = set(FIELDS) - set(holdout.columns)
    if missing_fields:
        raise ValueError(f"Holdout is missing label fields: {sorted(missing_fields)}")

    v2_to_norms = build_v2_to_v1_norms(id_map, unique_contents)
    dev_ids = set(dev["content_id"].astype(str))
    holdout_ids = set(holdout["content_id"].astype(str))
    missing_ids = sorted((dev_ids | holdout_ids) - set(v2_to_norms))
    if missing_ids:
        raise ValueError(
            f"{len(missing_ids)} dev/holdout v2 IDs are absent from id_map; "
            f"examples: {missing_ids[:10]}"
        )
    dev_norms = set().union(*(v2_to_norms[value] for value in dev_ids))
    holdout_norms = set().union(*(v2_to_norms[value] for value in holdout_ids))
    shared_norms = dev_norms & holdout_norms
    shared_rows = holdout[
        holdout["content_id"].astype(str).map(
            lambda value: bool(v2_to_norms[value] & shared_norms)
        )
    ].copy()
    if len(shared_rows) != 4:
        raise ValueError(
            "Expected the four documented shared-norm holdout rows; "
            f"found {len(shared_rows)}."
        )
    excluded_ids = set(shared_rows["content_id"].astype(str))
    included = holdout.loc[~holdout["content_id"].astype(str).isin(excluded_ids)].copy()
    if len(included) != len(holdout) - 4:
        raise AssertionError("Sensitivity holdout row count is not exactly full_n - 4.")

    summary_rows: list[dict[str, object]] = []
    class_rows: list[dict[str, object]] = []
    prediction_inputs: list[tuple[str, str, pd.DataFrame]] = []

    if "field" not in tfidf_all.columns:
        raise ValueError("TF-IDF prediction file must contain the field column.")
    for field in FIELDS:
        subset = tfidf_all[tfidf_all["field"].astype(str).eq(field)].copy()
        if len(subset) != len(holdout):
            raise ValueError(
                f"Expected {len(holdout)} TF-IDF rows for {field}, found {len(subset)}."
            )
        aligned = validate_prediction_rows(
            subset, holdout, field, "pred", "TF-IDF"
        )
        prediction_inputs.append(("TF-IDF", field, aligned))

    hybrid_required = {"text", "gold", "pred_hybrid"}
    if not hybrid_required.issubset(hybrid_all.columns):
        raise ValueError(
            f"Hybrid prediction file is missing {sorted(hybrid_required - set(hybrid_all.columns))}"
        )
    if len(hybrid_all) != len(holdout):
        raise ValueError(
            f"Expected {len(holdout)} hybrid rows, found {len(hybrid_all)}."
        )
    hybrid_aligned = validate_prediction_rows(
        hybrid_all, holdout, "sender_type", "pred_hybrid", "Hybrid"
    )
    prediction_inputs.append(("Hybrid", "sender_type", hybrid_aligned))

    for model, field, aligned in prediction_inputs:
        full = aligned.copy()
        reduced = aligned[~aligned["content_id"].isin(excluded_ids)].copy()
        for scope, frame in (("full_200", full), ("without_shared_4", reduced)):
            summary, per_class = metric_rows(frame, model, field, scope)
            summary_rows.append(summary)
            class_rows.extend(per_class)

    summary_df = pd.DataFrame(summary_rows)
    class_df = pd.DataFrame(class_rows)
    excluded_records = []
    for row in shared_rows.to_dict("records"):
        content_id = str(row["content_id"])
        norms = sorted(v2_to_norms[content_id] & shared_norms)
        excluded_records.append(
            {"content_id": content_id, "text": row["text"], "shared_norm_v1": "|".join(norms)}
        )
    excluded_df = pd.DataFrame(excluded_records).sort_values("content_id")

    lines = [
        "# Độ nhạy holdout khi loại bốn dòng dùng chung norm v1",
        "",
        "Chỉ dùng nhãn holdout và các dự đoán đã lưu; không fit hoặc chạy lại bất kỳ mô hình nào. "
        "Kết quả chính vẫn là holdout đủ 200 dòng; bảng 196 dòng dưới đây chỉ là phân tích độ nhạy.",
        "",
        "## Chỉ số tổng thể",
        "",
        "| Mô hình | Trường | Tập | n | Accuracy | Cohen's κ | Macro-F1 |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for row in summary_rows:
        lines.append(
            f"| {row['model']} | `{row['field']}` | {row['scope']} | {row['n']} | "
            f"{format_decimal(float(row['accuracy']))} | "
            f"{format_decimal(float(row['cohen_kappa']))} | "
            f"{format_decimal(float(row['macro_f1']))} |"
        )
    lines.extend(
        [
            "",
            "## F1 theo lớp",
            "",
            "| Mô hình | Trường | Tập | Lớp | Support | F1 |",
            "|---|---|---|---|---:|---:|",
        ]
    )
    for row in class_rows:
        lines.append(
            f"| {row['model']} | `{row['field']}` | {row['scope']} | `{row['label']}` | "
            f"{row['support']} | {format_decimal(float(row['f1']))} |"
        )
    lines.extend(
        [
            "",
            "Hybrid chỉ có dự đoán `sender_type` trong file nguồn; `content_type` và "
            "`nhac_dia_danh` không được tính cho Hybrid.",
            "",
            f"Dòng bị loại: {', '.join(sorted(excluded_ids))}. "
            f"Số norm v1 dùng chung giữa dev và holdout: {len(shared_norms)}.",
            "",
        ]
    )

    output_files = {
        "summary": out / "holdout_sensitivity_summary.csv",
        "by_class": out / "holdout_sensitivity_by_class.csv",
        "excluded_rows": out / "excluded_shared_norm_rows.csv",
        "markdown": out / "holdout_sensitivity.md",
        "metadata": out / "run_metadata.json",
    }
    out.mkdir(parents=True)
    summary_df.to_csv(output_files["summary"], index=False, encoding="utf-8-sig")
    class_df.to_csv(output_files["by_class"], index=False, encoding="utf-8-sig")
    excluded_df.to_csv(output_files["excluded_rows"], index=False, encoding="utf-8-sig")
    output_files["markdown"].write_text("\n".join(lines), encoding="utf-8")

    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "parameters": vars(args),
        "python_version": sys.version.split()[0],
        "library_versions": {
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "scikit_learn": sklearn.__version__,
        },
        "n_holdout_full": int(len(holdout)),
        "n_holdout_excluded": int(len(shared_rows)),
        "n_holdout_sensitivity": int(len(included)),
        "shared_norm_v1": sorted(shared_norms),
        "excluded_v2_ids": sorted(excluded_ids),
        "models_rerun": False,
        "sha256_inputs": {
            key: sha256_file(path) for key, path in paths.items()
        },
    }
    output_files["metadata"].write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(summary_df.to_string(index=False))
    print(f"\nExcluded holdout rows: {len(shared_rows)}")
    print(f"Results written to {out}")


if __name__ == "__main__":
    main()
