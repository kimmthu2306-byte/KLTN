#!/usr/bin/env python3
"""Compute sampling-weighted metrics from a completed v3 holdout evaluation."""

import argparse
import hashlib
import json
import math
import platform
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn


FIELDS = ["sender_type", "content_type", "nhac_dia_danh"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def score(y_true, y_pred, weights, n_labels):
    confusion = np.bincount(
        y_true * n_labels + y_pred,
        weights=weights,
        minlength=n_labels * n_labels,
    ).reshape(n_labels, n_labels)
    total = confusion.sum()
    diagonal = np.diag(confusion)
    support = confusion.sum(axis=1)
    predicted_support = confusion.sum(axis=0)
    precision = np.divide(
        diagonal, predicted_support,
        out=np.zeros(n_labels, dtype=float), where=predicted_support != 0,
    )
    recall = np.divide(
        diagonal, support,
        out=np.zeros(n_labels, dtype=float), where=support != 0,
    )
    f1_values = np.divide(
        2 * precision * recall, precision + recall,
        out=np.zeros(n_labels, dtype=float), where=(precision + recall) != 0,
    )
    observed_agreement = diagonal.sum() / total
    expected_agreement = np.dot(support, predicted_support) / total**2
    kappa = (
        (observed_agreement - expected_agreement) / (1 - expected_agreement)
        if expected_agreement < 1 else None
    )
    return {
        "accuracy": float(observed_agreement),
        "kappa": float(kappa) if kappa is not None and math.isfinite(kappa) else None,
        "macro_f1": float(f1_values.mean()),
        "confusion_matrix_weighted": confusion.tolist(),
        "per_class_values": {
            "precision": precision.tolist(),
            "recall": recall.tolist(),
            "f1": f1_values.tolist(),
            "weighted_support": support.tolist(),
        },
    }


def percentile_ci(values):
    values = np.asarray(values, dtype=float)
    finite = values[np.isfinite(values)]
    if not len(finite):
        return [None, None]
    return [
        float(np.percentile(finite, 2.5)),
        float(np.percentile(finite, 97.5)),
    ]


def fmt(value):
    return "NA" if value is None or not math.isfinite(value) else f"{value:.3f}"


def fmt_interval(values):
    if values[0] is None or values[1] is None:
        return "NA"
    return f"{values[0]:.3f}–{values[1]:.3f}"


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ch4_common.io import configure_utf8_console

    configure_utf8_console()
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", required=True)
    parser.add_argument("--sampling-meta", required=True)
    parser.add_argument("--predictions", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--n-boot", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    test_path = Path(args.test)
    meta_path = Path(args.sampling_meta)
    predictions_path = Path(args.predictions)
    out_dir = Path(args.out_dir)
    inputs = [test_path, meta_path, predictions_path]
    for path in inputs:
        if not path.is_file():
            sys.exit(f"Input file not found: {path}")
    if not out_dir.is_dir():
        sys.exit(f"Output directory not found: {out_dir}")
    output_paths = [
        out_dir / "holdout_weighted_metrics.json",
        out_dir / "holdout_weighted_metrics.md",
        out_dir / "weighted_run_metadata.json",
    ]
    existing = [str(path) for path in output_paths if path.exists()]
    if existing:
        sys.exit(f"Refusing to overwrite: {', '.join(existing)}")
    if args.n_boot < 1:
        sys.exit("--n-boot must be at least 1.")

    test = pd.read_csv(test_path, dtype=str, keep_default_na=False,
                       encoding="utf-8-sig", low_memory=False)
    meta = pd.read_csv(meta_path, dtype=str, keep_default_na=False,
                       encoding="utf-8-sig", low_memory=False)
    predictions = pd.read_csv(predictions_path, dtype=str, keep_default_na=False,
                               encoding="utf-8-sig", low_memory=False)

    required_test = {"content_id", "text", "n", *FIELDS}
    required_meta = {"content_id", "stratum", "inclusion_probability"}
    required_predictions = {"text", "field", "gold", "pred"}
    for name, frame, required in [
        ("test", test, required_test),
        ("sampling metadata", meta, required_meta),
        ("predictions", predictions, required_predictions),
    ]:
        missing = required - set(frame.columns)
        if missing:
            sys.exit(f"{name} is missing columns: {sorted(missing)}")
    if test["content_id"].duplicated().any() or test["text"].duplicated().any():
        sys.exit("Test content_id and text must both be unique.")
    if meta["content_id"].duplicated().any():
        sys.exit("Sampling metadata content_id must be unique.")
    if set(test["content_id"]) != set(meta["content_id"]):
        sys.exit("Test IDs do not match sampling metadata IDs.")
    if set(predictions["field"]) != set(FIELDS):
        sys.exit("Prediction fields do not match the three expected targets.")

    meta["inclusion_probability"] = pd.to_numeric(
        meta["inclusion_probability"], errors="raise"
    )
    test["n"] = pd.to_numeric(test["n"], errors="raise")
    if (meta["inclusion_probability"] <= 0).any():
        sys.exit("Inclusion probabilities must be positive.")
    if (test["n"] <= 0).any():
        sys.exit("Frequency n must be positive.")

    id_by_text = test.set_index("text")["content_id"]
    predictions["content_id"] = predictions["text"].map(id_by_text)
    if predictions["content_id"].isna().any():
        sys.exit("Some prediction texts are absent from the adjudicated test.")
    if predictions.duplicated(["field", "content_id"]).any():
        sys.exit("Duplicate predictions for a field/content_id pair.")
    if predictions.groupby("field").size().to_dict() != {
        field: len(test) for field in FIELDS
    }:
        sys.exit("Expected exactly one prediction per test row and field.")

    test_labels = test.set_index("content_id")[FIELDS]
    predictions["expected_gold"] = [
        test_labels.at[cid, field]
        for cid, field in zip(predictions["content_id"], predictions["field"])
    ]
    if not predictions["gold"].eq(predictions["expected_gold"]).all():
        sys.exit("Predicted output gold labels differ from the adjudicated test.")

    frame = predictions.merge(
        test[["content_id", "n"]], on="content_id", how="left", validate="many_to_one"
    ).merge(
        meta[["content_id", "stratum", "inclusion_probability"]],
        on="content_id", how="left", validate="many_to_one"
    )
    frame["weight_unique_content"] = 1.0 / frame["inclusion_probability"]
    frame["weight_transactions"] = (
        frame["n"] / frame["inclusion_probability"]
    )

    rng = np.random.default_rng(args.seed)
    results = {
        "estimands": {
            "unique_content_pool": "weight = 1 / inclusion_probability",
            "transaction_frequency_weighted": (
                "weight = n / inclusion_probability"
            ),
        },
        "sampling_strata": meta["stratum"].value_counts().to_dict(),
        "bootstrap": {
            "replicates": args.n_boot,
            "method": "percentile bootstrap, resampling with replacement within each sampling stratum",
            "seed": args.seed,
        },
        "fields": {},
    }

    descriptions = {
        "weight_unique_content": "unique_content_pool",
        "weight_transactions": "transaction_frequency_weighted",
    }
    md = [
        "# Holdout v3: sampling-weighted metrics",
        "",
        "Point estimates use inverse inclusion probabilities from the stratified "
        "sample. The transaction-frequency estimand additionally multiplies by "
        "`n`, the number of source rows represented by each unique content.",
        "",
        "95% intervals use a percentile bootstrap resampling within each of the "
        "four original predicted-sender strata. They are conditional on this "
        "sampling design and are not the unweighted intervals from the baseline "
        "evaluation.",
        "",
        f"Bootstrap replicates: {args.n_boot}; seed: {args.seed}.",
        "",
        "| Estimand | Field | Weighted accuracy (95% CI) | Weighted κ (95% CI) | Weighted macro-F1 (95% CI) |",
        "|---|---|---:|---:|---:|",
    ]

    for field in FIELDS:
        subset = frame.loc[frame["field"].eq(field)].reset_index(drop=True)
        y_true = subset["gold"].to_numpy()
        y_pred = subset["pred"].to_numpy()
        labels = sorted(set(y_true) | set(y_pred))
        results["fields"][field] = {}

        for weight_column, estimand in descriptions.items():
            weights = subset[weight_column].to_numpy(dtype=float)
            label_index = {label: index for index, label in enumerate(labels)}
            y_true_index = np.array([label_index[value] for value in y_true])
            y_pred_index = np.array([label_index[value] for value in y_pred])
            point = score(y_true_index, y_pred_index, weights, len(labels))
            per_class = [
                {
                    "label": label,
                    "precision": point["per_class_values"]["precision"][index],
                    "recall": point["per_class_values"]["recall"][index],
                    "f1": point["per_class_values"]["f1"][index],
                    "weighted_support": point["per_class_values"]["weighted_support"][index],
                }
                for index, label in enumerate(labels)
            ]
            point["labels"] = labels
            point["per_class"] = per_class
            del point["per_class_values"]
            boot = {"accuracy": [], "kappa": [], "macro_f1": []}

            strata_indices = [
                group.index.to_numpy()
                for _, group in subset.groupby("stratum", sort=True)
            ]
            for _ in range(args.n_boot):
                selected = np.concatenate([
                    indices[rng.integers(0, len(indices), size=len(indices))]
                    for indices in strata_indices
                ])
                sample_weights = weights[selected]
                sample_score = score(
                    y_true_index[selected],
                    y_pred_index[selected],
                    sample_weights,
                    len(labels),
                )
                for metric in boot:
                    boot[metric].append(sample_score[metric])

            intervals = {metric: percentile_ci(values) for metric, values in boot.items()}
            results["fields"][field][estimand] = {
                **point,
                "weight_sum": float(weights.sum()),
                "effective_sample_size": float(weights.sum() ** 2 / np.square(weights).sum()),
                "confidence_intervals_95": intervals,
            }

            md.append(
                f"| {estimand} | `{field}` | "
                f"{fmt(point['accuracy'])} ({fmt_interval(intervals['accuracy'])}) | "
                f"{fmt(point['kappa'])} ({fmt_interval(intervals['kappa'])}) | "
                f"{fmt(point['macro_f1'])} ({fmt_interval(intervals['macro_f1'])}) |"
            )

    results_path, md_path, metadata_path = output_paths
    results_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    run_metadata = {
        "recorded_at": datetime.now().astimezone().isoformat(),
        "command": {
            "test": str(test_path),
            "sampling_meta": str(meta_path),
            "predictions": str(predictions_path),
            "out_dir": str(out_dir),
            "n_boot": args.n_boot,
            "seed": args.seed,
        },
        "python": sys.version,
        "platform": platform.platform(),
        "libraries": {
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "scikit_learn": sklearn.__version__,
        },
        "input_sha256": {str(path): sha256(path) for path in inputs},
        "script_sha256": sha256(Path(__file__)),
        "output_sha256": {
            str(path): sha256(path) for path in [results_path, md_path]
        },
    }
    metadata_path.write_text(
        json.dumps(run_metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    for field in FIELDS:
        for estimand, values in results["fields"][field].items():
            print(
                f"{field} {estimand}: "
                f"accuracy={fmt(values['accuracy'])}, "
                f"kappa={fmt(values['kappa'])}, "
                f"macro_f1={fmt(values['macro_f1'])}"
            )
    print(f"Saved weighted metrics under {out_dir}")


if __name__ == "__main__":
    main()
