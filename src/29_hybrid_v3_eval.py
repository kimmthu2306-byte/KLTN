#!/usr/bin/env python3
"""Evaluate the organization-rule hybrid on the saved v3 holdout predictions."""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import platform
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn


ROOT = Path(__file__).resolve().parents[1]
SRC = Path(__file__).resolve().parent
FIELDS = ("sender_type",)
EXPECTED_RULES_12 = {
    "cong_ty": r"\bcong ty\b|\bcty\b",
    "tnhh": r"\btnhh\b|\btrach nhiem huu han\b",
    "ctcp": r"\bctcp\b|\bcong ty co phan\b",
}
EXPECTED_CANDIDATE_RULES = {
    "ctcp": r"\bctcp\b",
    "tnhh": r"\btnhh\b",
    "cong_ty": r"\bcong ty\b",
}
MODEL_DESCRIPTION = (
    "TF-IDF character n-grams (2,5), min_df=2, sublinear_tf=True; "
    "LogisticRegression(class_weight=balanced,max_iter=2000)"
)
WEIGHT_NAMES = (
    "unweighted",
    "unique_content_pool",
    "transaction_frequency_weighted",
)
METRICS = ("accuracy", "kappa", "macro_f1")


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load Python module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assigned_dict(path: Path, name: str) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            if isinstance(value, dict):
                return value
    return {}


def compiled_rule_dict(path: Path, name: str) -> dict[str, str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ) and isinstance(node.value, ast.Dict):
            rules = {}
            for key, value in zip(node.value.keys, node.value.values):
                if (
                    isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Attribute)
                    and value.func.attr == "compile"
                    and value.args
                ):
                    rules[ast.literal_eval(key)] = ast.literal_eval(value.args[0])
            return rules
    return {}


def regex_calls(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "compile"
            and node.args
        ):
            try:
                found.append(ast.literal_eval(node.args[0]))
            except (ValueError, TypeError):
                found.append("<dynamic regex>")
    return found


def print_regex_comparison(
    rules_12: dict, rules_evaluate: dict, candidate_rules: dict
) -> None:
    print("Regex definitions before hybrid evaluation:")
    print("rule      | 12_hybrid_org_rule_eval.py | evaluate_org_rules.py")
    for name in ("cong_ty", "tnhh", "ctcp"):
        pattern_12 = rules_12.get(name, "<missing>")
        pattern_eval = rules_evaluate.get(name, "<none; reads matched_rules>")
        print(f"{name:9} | {pattern_12} | {pattern_eval}")
    print("Upstream sample_org_candidates.py:", candidate_rules)
    if rules_12 != rules_evaluate or rules_12 != candidate_rules:
        print(
            "DIFFERENCE: detected. User selected the expanded regex definitions "
            "from script 12; proceeding with that confirmed choice."
        )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def wilson_ci(successes: int, total: int) -> list[float | None]:
    if total == 0:
        return [None, None]
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = p + z * z / (2 * total)
    spread = z * math.sqrt(
        p * (1 - p) / total + z * z / (4 * total * total)
    )
    return [
        float((center - spread) / denominator),
        float((center + spread) / denominator),
    ]


def percentile_ci(values: list[float]) -> list[float | None]:
    finite = np.asarray(values, dtype=float)
    finite = finite[np.isfinite(finite)]
    if len(finite) == 0:
        return [None, None]
    return [
        float(np.percentile(finite, 2.5)),
        float(np.percentile(finite, 97.5)),
    ]


def label_scores(helper, gold, predictions, weights, labels):
    indices = {label: index for index, label in enumerate(labels)}
    y = np.asarray([indices[value] for value in gold], dtype=int)
    pred = np.asarray([indices[value] for value in predictions], dtype=int)
    result = helper.score(y, pred, weights, len(labels))
    per_class = [
        {
            "label": label,
            "precision": result["per_class_values"]["precision"][i],
            "recall": result["per_class_values"]["recall"][i],
            "f1": result["per_class_values"]["f1"][i],
            "weighted_support": result["per_class_values"]["weighted_support"][i],
        }
        for i, label in enumerate(labels)
    ]
    return {
        "accuracy": result["accuracy"],
        "kappa": result["kappa"],
        "macro_f1": result["macro_f1"],
        "confusion_matrix_weighted": result["confusion_matrix_weighted"],
        "labels": list(labels),
        "per_class": per_class,
    }


def fmt(value) -> str:
    return "NA" if value is None else f"{value:.4f}"


def fmt_ci(values) -> str:
    if values[0] is None or values[1] is None:
        return "NA"
    return f"{values[0]:.4f} to {values[1]:.4f}"


def main() -> None:
    sys.path.insert(0, str(SRC))
    from ch4_common.io import configure_utf8_console, read_csv

    configure_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", required=True)
    parser.add_argument("--test-original", required=True)
    parser.add_argument("--test-adjudicated", required=True)
    parser.add_argument("--sampling-meta", required=True)
    parser.add_argument("--baseline-predictions", required=True)
    parser.add_argument("--baseline-run-metadata", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--n-boot", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    path_12 = SRC / "12_hybrid_org_rule_eval.py"
    path_evaluate = SRC / "evaluate_org_rules.py"
    path_candidates = SRC / "sample_org_candidates.py"
    rules_12 = assigned_dict(path_12, "RULES")
    rules_evaluate = assigned_dict(path_evaluate, "RULES")
    all_candidate_rules = compiled_rule_dict(path_candidates, "RULES")
    candidate_rules = {
        name: all_candidate_rules[name]
        for name in ("cong_ty", "tnhh", "ctcp")
        if name in all_candidate_rules
    }
    print_regex_comparison(rules_12, rules_evaluate, candidate_rules)
    if rules_12 != EXPECTED_RULES_12:
        raise SystemExit(
            "Script 12 regex definitions changed since the user confirmed them; "
            "stop and ask before evaluating."
        )
    if candidate_rules != EXPECTED_CANDIDATE_RULES:
        raise SystemExit(
            "Candidate-generation regex definitions changed; stop and ask before evaluating."
        )
    eval_regexes = regex_calls(path_evaluate)
    if eval_regexes:
        raise SystemExit(
            "evaluate_org_rules.py now contains regex definitions; stop and ask "
            "before evaluating."
        )

    out = resolve_path(args.out)
    if out.exists():
        raise SystemExit(f"Refusing to overwrite existing result directory: {out}")
    if args.n_boot < 1:
        raise SystemExit("--n-boot must be at least 1.")

    paths = {
        "dev": resolve_path(args.dev),
        "test_original": resolve_path(args.test_original),
        "test_adjudicated": resolve_path(args.test_adjudicated),
        "sampling_meta": resolve_path(args.sampling_meta),
        "baseline_predictions": resolve_path(args.baseline_predictions),
        "baseline_run_metadata": resolve_path(args.baseline_run_metadata),
    }
    for name, path in paths.items():
        if not path.is_file():
            raise FileNotFoundError(f"{name} file not found: {path}")
    if path_12.resolve() == out or out in path_12.resolve().parents:
        raise ValueError("Output directory cannot contain source scripts.")

    dev = read_csv(paths["dev"], dtype=str, keep_default_na=False)
    original = read_csv(paths["test_original"], dtype=str, keep_default_na=False)
    adjudicated = read_csv(paths["test_adjudicated"], dtype=str, keep_default_na=False)
    meta = read_csv(paths["sampling_meta"], dtype=str, keep_default_na=False)
    saved_predictions = read_csv(
        paths["baseline_predictions"], dtype=str, keep_default_na=False
    )
    baseline_run = json.loads(
        paths["baseline_run_metadata"].read_text(encoding="utf-8")
    )

    required = {"content_id", "text", "n", "sender_type"}
    for name, frame in (("original", original), ("adjudicated", adjudicated)):
        missing = required - set(frame.columns)
        if missing:
            raise ValueError(f"{name} test is missing columns: {sorted(missing)}")
    if len(original) != 300 or len(adjudicated) != 300:
        raise ValueError("Both v3 test files must contain exactly 300 rows.")
    if (
        original.content_id.tolist() != adjudicated.content_id.tolist()
        or original.text.tolist() != adjudicated.text.tolist()
    ):
        raise ValueError("Original and adjudicated test IDs/text do not align.")
    if original.content_id.duplicated().any() or original.text.duplicated().any():
        raise ValueError("Test content_id and text must be unique.")
    if not {"content_id", "stratum", "inclusion_probability"}.issubset(meta.columns):
        raise ValueError("Sampling metadata is missing required columns.")
    if meta.content_id.duplicated().any() or set(meta.content_id) != set(original.content_id):
        raise ValueError("Sampling metadata IDs do not match the v3 test.")
    if not {"text", "field", "gold", "pred"}.issubset(saved_predictions.columns):
        raise ValueError("Saved baseline predictions have an unexpected schema.")

    expected_model = baseline_run["evaluation_protocol"]["model"]
    current_baseline_hash = sha256_file(SRC / "09_holdout_eval.py")
    if expected_model != MODEL_DESCRIPTION:
        raise ValueError("Saved predictions were produced by a different model configuration.")
    if baseline_run["input_sha256"]["baseline_script"] != current_baseline_hash:
        raise ValueError("The baseline script hash differs from the saved evaluation run.")
    if baseline_run["input_sha256"]["dev"] != sha256_file(paths["dev"]):
        raise ValueError("The dev data hash differs from the saved baseline run.")
    if baseline_run["evaluation_protocol"]["training_scope"] != (
        "hand_eval_v2.csv only; v3 labels used only for evaluation"
    ):
        raise ValueError("Saved baseline provenance does not confirm v2-only training.")

    sender_predictions = saved_predictions.loc[
        saved_predictions.field.eq("sender_type")
    ].copy()
    if len(sender_predictions) != 300 or sender_predictions.text.duplicated().any():
        raise ValueError("Saved sender_type predictions must cover 300 unique texts.")
    pred_by_text = sender_predictions.set_index("text")["pred"]
    if set(pred_by_text.index) != set(original.text):
        raise ValueError("Saved predictions do not match the current v3 text set.")
    expected_gold = adjudicated.set_index("text")["sender_type"]
    if not sender_predictions.set_index("text")["gold"].equals(expected_gold.loc[pred_by_text.index]):
        raise ValueError("Saved prediction gold column does not match the adjudicated file.")

    meta["inclusion_probability"] = pd.to_numeric(
        meta["inclusion_probability"], errors="raise"
    )
    original["n"] = pd.to_numeric(original["n"], errors="raise")
    if (meta.inclusion_probability <= 0).any() or (original.n <= 0).any():
        raise ValueError("Inclusion probabilities and n must be positive.")
    meta_by_id = meta.set_index("content_id")
    ordered_meta = meta_by_id.loc[original.content_id]
    strata = ordered_meta["stratum"].to_numpy(dtype=str)
    probabilities = ordered_meta["inclusion_probability"].to_numpy(dtype=float)
    frequencies = original["n"].to_numpy(dtype=float)
    weight_sets = {
        "unweighted": np.ones(len(original), dtype=float),
        "unique_content_pool": 1.0 / probabilities,
        "transaction_frequency_weighted": frequencies / probabilities,
    }

    hybrid12 = load_module(path_12, "hybrid_rules_12")
    if hybrid12.RULES != EXPECTED_RULES_12:
        raise SystemExit("Loaded script 12 rules differ from the confirmed rule set.")
    hits = hybrid12.rule_hits(original.text.tolist())
    if list(hits.columns) != ["cong_ty", "tnhh", "ctcp"] or len(hits) != len(original):
        raise ValueError("Rule hit function returned an unexpected schema or row count.")
    baseline_pred = original.text.map(pred_by_text).to_numpy(dtype=str)
    rule_hit_names = [
        "|".join(name for name in hits.columns if bool(hits.at[i, name]))
        for i in range(len(hits))
    ]
    any_hit = hits.any(axis=1).to_numpy(dtype=bool)
    hybrid_pred = baseline_pred.copy()
    hybrid_pred[any_hit] = "to_chuc"
    changed = baseline_pred != hybrid_pred

    helper = load_module(SRC / "28_holdout_v3_weighted_metrics.py", "holdout_weighted_metrics_28")
    metrics = {}
    bootstrap_rng = np.random.default_rng(args.seed)
    strata_indices = [
        np.flatnonzero(strata == value)
        for value in sorted(set(strata))
    ]
    for basis, gold_frame in (("original", original), ("adjudicated", adjudicated)):
        gold = gold_frame.sender_type.to_numpy(dtype=str)
        labels = sorted(set(gold) | set(baseline_pred) | set(hybrid_pred))
        metrics[basis] = {"baseline": {}, "hybrid": {}, "paired_difference": {}}
        for weight_name, weights in weight_sets.items():
            metrics[basis]["baseline"][weight_name] = label_scores(
                helper, gold, baseline_pred, weights, labels
            )
            metrics[basis]["hybrid"][weight_name] = label_scores(
                helper, gold, hybrid_pred, weights, labels
            )
            differences = {metric: [] for metric in METRICS}
            for _ in range(args.n_boot):
                selected = np.concatenate([
                    indices[bootstrap_rng.integers(0, len(indices), size=len(indices))]
                    for indices in strata_indices
                ])
                base_score = label_scores(
                    helper, gold[selected], baseline_pred[selected],
                    weights[selected], labels
                )
                hybrid_score = label_scores(
                    helper, gold[selected], hybrid_pred[selected],
                    weights[selected], labels
                )
                for metric in METRICS:
                    base_value = base_score[metric]
                    hybrid_value = hybrid_score[metric]
                    differences[metric].append(
                        np.nan if base_value is None or hybrid_value is None
                        else hybrid_value - base_value
                    )
            metrics[basis]["paired_difference"][weight_name] = {
                metric: {
                    "point": (
                        metrics[basis]["hybrid"][weight_name][metric]
                        - metrics[basis]["baseline"][weight_name][metric]
                    ),
                    "ci95": percentile_ci(values),
                }
                for metric, values in differences.items()
            }

    rule_statistics = {}
    for basis, gold_frame in (("original", original), ("adjudicated", adjudicated)):
        gold = gold_frame.sender_type.to_numpy(dtype=str)
        rule_statistics[basis] = {}
        for rule_name in hits.columns:
            selected = hits[rule_name].to_numpy(dtype=bool)
            n_match = int(selected.sum())
            successes = int((gold[selected] == "to_chuc").sum())
            rule_statistics[basis][rule_name] = {
                "matched_rows": n_match,
                "true_to_chuc": successes,
                "false_to_chuc": n_match - successes,
                "precision": successes / n_match if n_match else None,
                "precision_ci95_wilson": wilson_ci(successes, n_match),
            }
        changed_count = int(changed.sum())
        correct_before = baseline_pred == gold
        correct_after = hybrid_pred == gold
        rule_statistics[basis]["impact"] = {
            "labels_changed": changed_count,
            "errors_corrected": int((changed & ~correct_before & correct_after).sum()),
            "correct_predictions_made_wrong": int(
                (changed & correct_before & ~correct_after).sum()
            ),
            "changed_but_still_wrong": int(
                (changed & ~correct_before & ~correct_after).sum()
            ),
            "rule_matched_rows_any": int(any_hit.sum()),
        }

    predictions_out = original[
        ["content_id", "text", "n"]
    ].copy()
    predictions_out["sampling_stratum"] = strata
    predictions_out["baseline_pred"] = baseline_pred
    predictions_out["rule_hits"] = rule_hit_names
    predictions_out["rule_forced"] = any_hit
    predictions_out["hybrid_pred"] = hybrid_pred
    predictions_out["original_sender_type"] = original.sender_type.to_numpy(dtype=str)
    predictions_out["adjudicated_sender_type"] = adjudicated.sender_type.to_numpy(dtype=str)

    result = {
        "baseline_predictions_reused": True,
        "baseline_model": MODEL_DESCRIPTION,
        "training_scope": "hand_eval_v2.csv only; no v3 labels used for fit or tuning",
        "rule_choice": "script12_expanded_confirmed_by_user",
        "rule_definitions": rules_12,
        "candidate_generator_rule_definitions": candidate_rules,
        "evaluate_org_rules_regex_definitions": rules_evaluate,
        "regex_definition_mismatch": True,
        "bootstrap": {
            "replicates": args.n_boot,
            "seed": args.seed,
            "method": "paired percentile bootstrap; resample with replacement within each sampling stratum",
        },
        "rows": len(original),
        "n_original_rows_marked_needs_review": int(
            original.review_status.astype(str).str.strip().eq("needs_review").sum()
        ) if "review_status" in original.columns else 0,
        "rule_statistics": rule_statistics,
        "metrics": metrics,
        "predictions": predictions_out.to_dict(orient="records"),
    }

    md = [
        "# Hybrid v3 evaluation: sender_type",
        "",
        "Baseline predictions were reused from the saved 900-row prediction file; "
        "the model was not fit or rerun. Original and adjudicated human labels are "
        "both reported. Rule-selected labels use the expanded definitions from "
        "`12_hybrid_org_rule_eval.py`, as confirmed by the user after the regex "
        "mismatch was disclosed.",
        "",
        "## Regex comparison",
        "",
        "| Rule | Script 12 (applied) | `evaluate_org_rules.py` | `sample_org_candidates.py` |",
        "|---|---|---|---|",
    ]
    for name in ("cong_ty", "tnhh", "ctcp"):
        md.append(
            f"| `{name}` | `{rules_12[name]}` | "
            f"No regex; consumes `matched_rules` | `{candidate_rules[name]}` |"
        )
    md += [
        "",
        "The candidate-generation patterns are narrower than the applied rules. "
        "The precision rows below therefore describe the expanded script-12 rules "
        "on v3, not the narrower historical candidate generator.",
        "",
    ]

    for basis, title in (("original", "Original labels"), ("adjudicated", "Adjudicated labels")):
        md += [f"## {title}", "", "### Overall metrics", "",
               "| Weighting | Model | Accuracy | Kappa | Macro-F1 |",
               "|---|---|---:|---:|---:|"]
        for weight_name in WEIGHT_NAMES:
            for model_name in ("baseline", "hybrid"):
                item = metrics[basis][model_name][weight_name]
                md.append(
                    f"| {weight_name} | {model_name} | {item['accuracy']:.4f} | "
                    f"{fmt(item['kappa'])} | {item['macro_f1']:.4f} |"
                )
        md += ["", "### Paired difference: hybrid minus baseline", "",
               "| Weighting | Metric | Difference | 95% paired bootstrap CI |",
               "|---|---|---:|---|"]
        for weight_name in WEIGHT_NAMES:
            for metric in METRICS:
                item = metrics[basis]["paired_difference"][weight_name][metric]
                md.append(
                    f"| {weight_name} | {metric} | {item['point']:.4f} | "
                    f"{fmt_ci(item['ci95'])} |"
                )
        md += ["", "### Per-class scores", "",
               "| Weighting | Model | Class | Precision | Recall | F1 | Support |",
               "|---|---|---|---:|---:|---:|---:|"]
        for weight_name in WEIGHT_NAMES:
            for model_name in ("baseline", "hybrid"):
                for item in metrics[basis][model_name][weight_name]["per_class"]:
                    support = (
                        f"{item['weighted_support']:.3f}"
                        if weight_name != "unweighted"
                        else str(int(round(item["weighted_support"])))
                    )
                    md.append(
                        f"| {weight_name} | {model_name} | `{item['label']}` | "
                        f"{item['precision']:.4f} | {item['recall']:.4f} | "
                        f"{item['f1']:.4f} | {support} |"
                    )
        md += ["", "### Unweighted confusion matrices", "",
               "Rows are gold labels; columns are predicted labels.", ""]
        for model_name in ("baseline", "hybrid"):
            item = metrics[basis][model_name]["unweighted"]
            labels = item["labels"]
            md += [f"**{model_name}**", ""]
            md.append("| Gold \\\\ Pred | " + " | ".join(f"`{label}`" for label in labels) + " |")
            md.append("|---|" + "---:|" * len(labels))
            for label, row in zip(labels, item["confusion_matrix_weighted"]):
                counts = [str(int(round(value))) for value in row]
                md.append(f"| `{label}` | " + " | ".join(counts) + " |")
            md.append("")
        md += ["### Rule precision and impact", "",
               "| Rule | Matched rows | Gold `to_chuc` | Precision | 95% Wilson CI |",
               "|---|---:|---:|---:|---|"]
        for name in ("cong_ty", "tnhh", "ctcp"):
            item = rule_statistics[basis][name]
            precision = "NA" if item["precision"] is None else f"{item['precision']:.4f}"
            ci = fmt_ci(item["precision_ci95_wilson"])
            md.append(
                f"| `{name}` | {item['matched_rows']} | {item['true_to_chuc']} | "
                f"{precision} | {ci} |"
            )
        impact = rule_statistics[basis]["impact"]
        md += [
            "",
            f"- Rows matching at least one rule: {impact['rule_matched_rows_any']}.",
            f"- Labels changed by the rule: {impact['labels_changed']}.",
            f"- Errors corrected: {impact['errors_corrected']}.",
            f"- Correct predictions made wrong: {impact['correct_predictions_made_wrong']}.",
            f"- Changed but still wrong: {impact['changed_but_still_wrong']}.",
            "",
        ]

    md += [
        "## Sampling and interpretation notes",
        "",
        "The holdout was sampled 75 per predicted-sender stratum. `unique_content_pool` "
        "uses inverse inclusion probability; `transaction_frequency_weighted` also "
        "multiplies by `n`. The original-label analysis includes the four rows that "
        "were marked `needs_review` before adjudication; the adjudicated analysis "
        "uses the user-confirmed final labels.",
        "",
        "Detailed weighted confusion matrices, predictions, rule hits, paired "
        "bootstrap intervals, and input/output hashes are in the JSON/CSV outputs "
        "and `run_metadata.json`.",
        "",
    ]

    out.mkdir(parents=False)
    prediction_path = out / "hybrid_v3_predictions.csv"
    metrics_path = out / "hybrid_v3_metrics.json"
    markdown_path = out / "hybrid_v3_result.md"
    metadata_path = out / "run_metadata.json"
    predictions_out.to_csv(prediction_path, index=False, encoding="utf-8-sig")
    metrics_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text("\n".join(md), encoding="utf-8")
    metadata = {
        "recorded_at": datetime.now().astimezone().isoformat(),
        "command": {
            "dev": str(paths["dev"]),
            "test_original": str(paths["test_original"]),
            "test_adjudicated": str(paths["test_adjudicated"]),
            "sampling_meta": str(paths["sampling_meta"]),
            "baseline_predictions": str(paths["baseline_predictions"]),
            "baseline_run_metadata": str(paths["baseline_run_metadata"]),
            "out": str(out),
            "n_boot": args.n_boot,
            "seed": args.seed,
        },
        "baseline_predictions_reused": True,
        "model_retrained": False,
        "model": MODEL_DESCRIPTION,
        "training_scope": "hand_eval_v2.csv only",
        "rule_choice": result["rule_choice"],
        "regex_comparison": {
            "script_12": rules_12,
            "evaluate_org_rules": rules_evaluate,
            "sample_org_candidates": candidate_rules,
            "mismatch": True,
            "user_confirmation": "use_12_expanded",
        },
        "bootstrap": result["bootstrap"],
        "python": sys.version,
        "platform": platform.platform(),
        "libraries": {
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "scikit_learn": sklearn.__version__,
        },
        "input_sha256": {
            name: {"path": str(path), "sha256": sha256_file(path)}
            for name, path in {
                **paths,
                "baseline_script": SRC / "09_holdout_eval.py",
                "rule_script_12": path_12,
                "rule_evaluator": path_evaluate,
                "candidate_generator": path_candidates,
                "metric_helper_28": SRC / "28_holdout_v3_weighted_metrics.py",
            }.items()
        },
        "output_sha256": {
            str(path): sha256_file(path)
            for path in (prediction_path, metrics_path, markdown_path)
        },
        "rows": {
            "test": len(original),
            "saved_sender_type_predictions": len(sender_predictions),
            "prediction_text_set_matches_test": True,
        },
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Completed hybrid v3 evaluation: {out}")
    for basis in ("original", "adjudicated"):
        impact = rule_statistics[basis]["impact"]
        print(
            f"{basis}: rule_changed={impact['labels_changed']}, "
            f"errors_corrected={impact['errors_corrected']}, "
            f"correct_to_wrong={impact['correct_predictions_made_wrong']}"
        )


if __name__ == "__main__":
    main()
