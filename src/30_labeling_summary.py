#!/usr/bin/env python3
"""Create consolidated labeling tables and figures from saved evaluations."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "labeling" / "summary_v1"
FIELDS = ["sender_type", "content_type", "nhac_dia_danh"]
FIELD_NAMES = {
    "sender_type": "Người gửi",
    "content_type": "Loại nội dung",
    "nhac_dia_danh": "Nhắc địa danh",
}
CLASS_NAMES = {
    "ca_nhan": "Cá nhân",
    "gia_dinh_nhom": "Gia đình/nhóm",
    "to_chuc": "Tổ chức",
    "khong_ro": "Không rõ",
    "ung_ho_thien_tai": "Ủng hộ thiên tai",
    "chi_ten_chuyen_tien": "Chỉ tên/chuyển tiền",
    "loi_chia_se_cau_chuc": "Chia sẻ/cầu chúc",
    "dieu_chuyen_noi_bo": "Điều chuyển nội bộ",
    "khac": "Khác",
    "co": "Có",
    "khong": "Không",
}
N_BOOT = 10_000
SEED = 42


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def valid_labels(series):
    values = series.astype("string").str.strip()
    return values.notna() & values.ne("")


def pct(count, total):
    return count / total * 100 if total else np.nan


def fmt(value, digits=3):
    if pd.isna(value):
        return "—"
    return f"{value:.{digits}f}".replace(".", ",")


def fmt_ci(value, ci):
    if value is None or pd.isna(value):
        return "—"
    return f"{fmt(value)} ({fmt(ci[0])}–{fmt(ci[1])})"


def write_csv(frame, name):
    frame.to_csv(OUT / name, index=False, encoding="utf-8-sig")


def generate_label_schema():
    v2 = load_json(ROOT / "data" / "labeling" / "labels_v2.json")["fields"]
    v3 = load_json(ROOT / "data" / "labeling" / "labels_v3.json")["fields"]
    dev = pd.read_csv(ROOT / "data" / "labeling" / "hand_eval_v2.csv")
    dev = dev[dev["review_status"].astype(str).str.strip().str.lower().ne("needs_review")]
    old = pd.read_csv(ROOT / "holdout_result_v1" / "holdout_predictions.csv")
    v3_holdout = pd.read_csv(ROOT / "data" / "labeling" / "hand_eval_v3_test_adjudicated.csv")
    sources = {"dev": dev, "holdout_old": old, "holdout_v3": v3_holdout}
    field_sources = {
        "dev": lambda data, field: data[field],
        "holdout_old": lambda data, field: data.loc[data["field"].eq(field), "gold"],
        "holdout_v3": lambda data, field: data[field],
    }

    rows = []
    for field in FIELDS:
        classes = v3[field]["values"]
        counts_by_split = {}
        for split, data in sources.items():
            values = field_sources[split](data, field)
            values = values[valid_labels(values)].astype(str).str.strip()
            counts = values.value_counts().to_dict()
            unknown = set(counts) - set(classes)
            if unknown:
                raise ValueError(f"{split}/{field}: labels absent from v3 schema: {sorted(unknown)}")
            counts_by_split[split] = (counts, len(values))

        for label, definition_v3 in classes.items():
            row = {
                "field": field,
                "field_name_vi": FIELD_NAMES[field],
                "field_definition_v2": v2[field]["mo_ta"],
                "field_definition_v3": v3[field]["mo_ta"],
                "class": label,
                "class_name_vi": CLASS_NAMES.get(label, label),
                "definition_v2": v2[field]["values"].get(label, ""),
                "definition_v3": definition_v3,
            }
            for split, (counts, total) in counts_by_split.items():
                row[f"{split}_n"] = int(counts.get(label, 0))
                row[f"{split}_pct"] = pct(row[f"{split}_n"], total)
                row[f"{split}_denominator"] = total
            rows.append(row)

    frame = pd.DataFrame(rows)
    write_csv(frame, "label_schema_and_distribution.csv")
    md = [
        "# Nhãn và phân bố lớp",
        "",
        "Tỷ lệ tính trên số nhãn hợp lệ của từng trường trong mỗi tập; dev loại một dòng `needs_review`.",
        "Holdout cũ dùng nhãn vàng đã lưu trong `holdout_result_v1/holdout_predictions.csv`.",
        "",
    ]
    for field in FIELDS:
        md += [f"## {FIELD_NAMES[field]} (`{field}`)", "",
               f"- Định nghĩa trường v2: {v2[field]['mo_ta']}",
               f"- Định nghĩa trường v3: {v3[field]['mo_ta']}", "",
               "| Lớp | Định nghĩa v2 | Định nghĩa v3 | Dev | Holdout cũ | Holdout v3 |",
               "|---|---|---|---:|---:|---:|"]
        subset = frame[frame["field"].eq(field)]
        for _, row in subset.iterrows():
            distribution = []
            for split in ("dev", "holdout_old", "holdout_v3"):
                distribution.append(
                    f"{row[f'{split}_n']} ({fmt(row[f'{split}_pct'], 1)}%)")
            md.append(
                f"| `{row['class']}` | {row['definition_v2'] or '—'} | "
                f"{row['definition_v3']} | " + " | ".join(distribution) + " |")
        md.append("")
    (OUT / "label_schema_and_distribution.md").write_text(
        "\n".join(md), encoding="utf-8")
    return v3


def generate_cv_and_dev():
    cv = load_json(ROOT / "cv_grouped_v2" / "cv_grouped.json")
    paired = load_json(ROOT / "paired_v2" / "paired_result.json")
    cv_rows = []
    for field in FIELDS:
        for kind in ("thường", "nhóm"):
            result = cv[field][kind]
            cv_rows.append({
                "field": field,
                "n": cv[field]["n"],
                "n_normalized_text_groups": cv[field]["n_groups"],
                "cv_method": kind,
                "kappa": result["kappa"],
                "kappa_ci_low": result["kappa_ci95"][0],
                "kappa_ci_high": result["kappa_ci95"][1],
                "macro_f1": result["macro_f1"],
                "macro_f1_ci_low": result["macro_f1_ci95"][0],
                "macro_f1_ci_high": result["macro_f1_ci95"][1],
                "normalized_text_overlap_rate": result["val_dup_rate"],
            })
    cv_frame = pd.DataFrame(cv_rows)
    write_csv(cv_frame, "dev_grouped_5fold_cv.csv")

    dev_rows = []
    for field in FIELDS:
        n = paired[field]["n"]
        for system, label in (
            ("tfidf_grouped", "TF-IDF, CV nhóm (mẫu ghép cặp)"),
            ("qwen_v3", "Qwen 3B v3"),
        ):
            result = paired[field]["systems"][system]
            dev_rows.append({
                "split": "dev",
                "field": field,
                "system": label,
                "estimand": "paired common subset",
                "n": n,
                "kappa": result["kappa"],
                "kappa_ci_low": result["kappa_ci95"][0],
                "kappa_ci_high": result["kappa_ci95"][1],
                "macro_f1": result["macro_f1"],
                "macro_f1_ci_low": result["macro_f1_ci95"][0],
                "macro_f1_ci_high": result["macro_f1_ci95"][1],
            })

    old_holdout = load_json(ROOT / "holdout_result_v1" / "holdout_metrics.json")
    v3_holdout = load_json(ROOT / "outputs" / "holdout_v3_result_v1" / "holdout_metrics.json")
    weighted = load_json(ROOT / "outputs" / "holdout_v3_result_v1" / "holdout_weighted_metrics.json")
    for field in FIELDS:
        result = old_holdout["fields"][field]
        dev_rows.append({
            "split": "holdout_old", "field": field, "system": "TF-IDF",
            "estimand": "unweighted", "n": result["n_test"],
            "kappa": result["kappa"], "kappa_ci_low": result["kappa_ci95"][0],
            "kappa_ci_high": result["kappa_ci95"][1],
        })
        result = v3_holdout["fields"][field]
        dev_rows.append({
            "split": "holdout_v3", "field": field, "system": "TF-IDF",
            "estimand": "unweighted", "n": result["n_test"],
            "kappa": result["kappa"], "kappa_ci_low": result["kappa_ci95"][0],
            "kappa_ci_high": result["kappa_ci95"][1],
        })
        for estimand, label in (
            ("unique_content_pool", "TF-IDF"),
            ("transaction_frequency_weighted", "TF-IDF"),
        ):
            result = weighted["fields"][field][estimand]
            ci = result["confidence_intervals_95"]["kappa"]
            dev_rows.append({
                "split": "holdout_v3", "field": field, "system": label,
                "estimand": estimand, "n": v3_holdout["fields"][field]["n_test"],
                "kappa": result["kappa"], "kappa_ci_low": ci[0],
                "kappa_ci_high": ci[1],
            })
    dev_frame = pd.DataFrame(dev_rows)
    write_csv(dev_frame, "kappa_comparison.csv")

    md = [
        "# Dev: Qwen, TF-IDF, và CV 5-fold",
        "",
        "Qwen và TF-IDF trong bảng dev là dự đoán trên cùng các mục có đủ nhãn và dự đoán "
        "của cả hai hệ; CI bootstrap ghép cặp, không bao gồm biến thiên do huấn luyện lại.",
        "",
        "| Trường | n chung | Hệ | κ (95% CI) | Macro-F1 (95% CI) |",
        "|---|---:|---|---:|---:|",
    ]
    for row in dev_rows[:len(FIELDS) * 2]:
        md.append(
            f"| `{row['field']}` | {row['n']} | {row['system']} | "
            f"{fmt_ci(row['kappa'], [row['kappa_ci_low'], row['kappa_ci_high']])} | "
            f"{fmt_ci(row.get('macro_f1'), [row.get('macro_f1_ci_low'), row.get('macro_f1_ci_high')])} |")
    md += [
        "",
        "## CV 5-fold",
        "",
        "| Trường | n | Số nhóm | Phương pháp | Trùng chuẩn hóa val/train | κ (95% CI) | Macro-F1 (95% CI) |",
        "|---|---:|---:|---|---:|---:|---:|",
    ]
    for row in cv_rows:
        md.append(
            f"| `{row['field']}` | {row['n']} | {row['n_normalized_text_groups']} | "
            f"{row['cv_method']} | {fmt(row['normalized_text_overlap_rate'] * 100, 1)}% | "
            f"{fmt_ci(row['kappa'], [row['kappa_ci_low'], row['kappa_ci_high']])} | "
            f"{fmt_ci(row['macro_f1'], [row['macro_f1_ci_low'], row['macro_f1_ci_high']])} |")
    md += [
        "",
        "## Vì sao khác script 08?",
        "",
        "- `10_grouped_cv.py` hiện loại đúng dòng `review_status=needs_review`; cả ba trường "
        "dùng 496 nhãn hợp lệ. Trước đó script 10 kiểm tra nhầm cột boolean `needs_review`, "
        "nên kết quả `cv_grouped_v1` có thể chứa thêm dòng cần rà soát.",
        "- CV thường trong `cv_grouped_v2` dùng cùng phương pháp StratifiedKFold như script 08; "
        "điểm làm tròn tới 3 chữ số phải khớp baseline script 08.",
        "- CV nhóm dùng StratifiedGroupKFold với khóa nội dung chuẩn hóa. Ở dữ liệu này "
        "496 mục tạo thành 496 nhóm và tỷ lệ nội dung chuẩn hóa trùng train/validation là 0%; "
        "khác biệt còn lại chủ yếu do cách phân bổ fold, không phải do bỏ các bản trùng.",
        "- Script 08 và script 10 dùng cùng seed chia fold; seed bootstrap khác nhau "
        "(script 08: 20261209; script 10: 42), nên CI có thể lệch nhẹ dù điểm chính trùng "
        "khi làm tròn.",
        "- Bảng Qwen/TF-IDF ghép cặp dùng 494 mục chung cho mỗi trường; vì vậy κ TF-IDF ở "
        "đó có thể khác một chút so với CV gộp trên toàn bộ 496 mục.",
        "",
    ]
    (OUT / "dev_evaluation.md").write_text("\n".join(md), encoding="utf-8")
    return dev_frame, cv_frame


def class_f1(y, pred, label, weights):
    actual = y == label
    guessed = pred == label
    tp = weights[actual & guessed].sum()
    fp = weights[~actual & guessed].sum()
    fn = weights[actual & ~guessed].sum()
    denom = 2 * tp + fp + fn
    return float(2 * tp / denom) if denom else np.nan


def bootstrap_f1_ci(y, pred, labels, weights=None, strata=None, reps=N_BOOT, seed=SEED):
    n = len(y)
    base_weights = np.ones(n, dtype=float) if weights is None else np.asarray(weights, dtype=float)
    if strata is None:
        stratum_indices = None
    else:
        strata = np.asarray(strata)
        stratum_indices = [np.flatnonzero(strata == value) for value in pd.unique(strata)]
    rng = np.random.default_rng(seed)
    intervals = {}
    for label in labels:
        if not np.any(y == label) and not np.any(pred == label):
            intervals[label] = (np.nan, np.nan)
            continue
        scores = np.empty(reps, dtype=float)
        for i in range(reps):
            if stratum_indices is None:
                idx = rng.integers(0, n, n)
            else:
                idx = np.concatenate([
                    rng.choice(group, size=len(group), replace=True)
                    for group in stratum_indices
                ])
            scores[i] = class_f1(y[idx], pred[idx], label, base_weights[idx])
        intervals[label] = tuple(np.nanpercentile(scores, [2.5, 97.5]))
    return intervals


def accuracy_ci(y, pred, reps=N_BOOT, seed=SEED):
    rng = np.random.default_rng(seed)
    n = len(y)
    scores = np.empty(reps)
    for i in range(reps):
        idx = rng.integers(0, n, n)
        scores[i] = np.mean(y[idx] == pred[idx])
    return tuple(np.percentile(scores, [2.5, 97.5]))


def generate_holdout_tables(schema_v3):
    old_metrics = load_json(ROOT / "holdout_result_v1" / "holdout_metrics.json")
    v3_metrics = load_json(ROOT / "outputs" / "holdout_v3_result_v1" / "holdout_metrics.json")
    weighted = load_json(ROOT / "outputs" / "holdout_v3_result_v1" / "holdout_weighted_metrics.json")
    old_predictions = pd.read_csv(ROOT / "holdout_result_v1" / "holdout_predictions.csv")
    v3_predictions = pd.read_csv(ROOT / "outputs" / "holdout_v3_result_v1" / "holdout_predictions.csv")
    v3_test = pd.read_csv(ROOT / "data" / "labeling" / "hand_eval_v3_test_adjudicated.csv")
    meta = pd.read_csv(ROOT / "data" / "labeling" / "hand_eval_v3_sampling_meta.csv")

    overall_rows, f1_rows = [], []
    for field_index, field in enumerate(FIELDS):
        classes = list(schema_v3[field]["values"])
        for split, frame, metrics in (
            ("holdout_old", old_predictions, old_metrics),
            ("holdout_v3", v3_predictions, v3_metrics),
        ):
            subset = frame.loc[frame["field"].eq(field)]
            y = subset["gold"].astype(str).to_numpy()
            pred = subset["pred"].astype(str).to_numpy()
            result = metrics["fields"][field]
            acc_ci = accuracy_ci(y, pred, seed=SEED + field_index)
            overall_rows.append({
                "split": split, "estimand": "unweighted", "field": field, "n": len(y),
                "accuracy": result["accuracy"], "accuracy_ci_low": acc_ci[0],
                "accuracy_ci_high": acc_ci[1], "kappa": result["kappa"],
                "kappa_ci_low": result["kappa_ci95"][0],
                "kappa_ci_high": result["kappa_ci95"][1],
                "macro_f1": result["macro_f1"],
                "macro_f1_ci_low": result["macro_f1_ci95"][0],
                "macro_f1_ci_high": result["macro_f1_ci95"][1],
            })
            ci_by_class = bootstrap_f1_ci(
                y, pred, classes, seed=SEED + field_index)
            per_class = {item["label"]: item for item in result["per_class"]}
            for label in classes:
                item = per_class.get(label)
                ci = ci_by_class[label]
                support = int(np.sum(y == label))
                f1_rows.append({
                    "split": split, "estimand": "unweighted", "field": field,
                    "class": label, "class_name_vi": CLASS_NAMES.get(label, label),
                    "support": support,
                    "weighted_support": np.nan if item is None else item.get("weighted_support", np.nan),
                    "f1": np.nan if item is None else item["f1"],
                    "f1_ci_low": ci[0], "f1_ci_high": ci[1],
                })

        subset = v3_test[["content_id", "text", "n"]].merge(
            v3_predictions.loc[v3_predictions["field"].eq(field), ["text", "gold", "pred"]],
            on="text", how="inner", validate="one_to_one")
        subset = subset.merge(
            meta[["content_id", "stratum", "inclusion_probability"]],
            on="content_id", how="left", validate="one_to_one")
        if subset["inclusion_probability"].isna().any():
            raise ValueError(f"Missing sampling weights for {field}")
        y = subset["gold"].astype(str).to_numpy()
        pred = subset["pred"].astype(str).to_numpy()
        strata = subset["stratum"].astype(str).to_numpy()
        weight_sets = {
            "unique_content_pool": 1 / subset["inclusion_probability"].to_numpy(),
            "transaction_frequency_weighted": (
                subset["n"].to_numpy(dtype=float) /
                subset["inclusion_probability"].to_numpy()),
        }
        for estimand, weights in weight_sets.items():
            result = weighted["fields"][field][estimand]
            ci = result["confidence_intervals_95"]
            overall_rows.append({
                "split": "holdout_v3", "estimand": estimand, "field": field, "n": len(y),
                "accuracy": result["accuracy"],
                "accuracy_ci_low": ci["accuracy"][0], "accuracy_ci_high": ci["accuracy"][1],
                "kappa": result["kappa"],
                "kappa_ci_low": ci["kappa"][0], "kappa_ci_high": ci["kappa"][1],
                "macro_f1": result["macro_f1"],
                "macro_f1_ci_low": ci["macro_f1"][0], "macro_f1_ci_high": ci["macro_f1"][1],
            })
            ci_by_class = bootstrap_f1_ci(
                y, pred, classes, weights=weights, strata=strata,
                seed=SEED + field_index + (100 if estimand == "transaction_frequency_weighted" else 0))
            weighted_classes = {item["label"]: item for item in result["per_class"]}
            for label in classes:
                item = weighted_classes.get(label)
                ci = ci_by_class[label]
                f1_rows.append({
                    "split": "holdout_v3", "estimand": estimand, "field": field,
                    "class": label, "class_name_vi": CLASS_NAMES.get(label, label),
                    "support": int(np.sum(y == label)),
                    "weighted_support": np.nan if item is None else item["weighted_support"],
                    "f1": np.nan if item is None else item["f1"],
                    "f1_ci_low": ci[0], "f1_ci_high": ci[1],
                })

    overall = pd.DataFrame(overall_rows)
    per_class = pd.DataFrame(f1_rows)
    write_csv(overall, "holdout_metrics_by_field.csv")
    write_csv(per_class, "holdout_per_class_f1.csv")

    conf_rows = []
    for split, metrics in (("holdout_old", old_metrics), ("holdout_v3", v3_metrics)):
        result = metrics["fields"]["sender_type"]
        for i, gold in enumerate(result["labels"]):
            for j, predicted in enumerate(result["labels"]):
                conf_rows.append({
                    "split": split, "gold": gold, "predicted": predicted,
                    "count": result["confusion_matrix"][i][j],
                })
    confusion = pd.DataFrame(conf_rows)
    write_csv(confusion, "sender_type_confusion_matrices.csv")
    create_confusion_figure(old_metrics, v3_metrics)
    return overall, per_class, confusion


def create_confusion_figure(old_metrics, v3_metrics):
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.4), constrained_layout=True)
    for ax, title, metrics in zip(
        axes, ("Holdout cũ (n=200)", "Holdout v3 (n=300)"), (old_metrics, v3_metrics)
    ):
        result = metrics["fields"]["sender_type"]
        labels = result["labels"]
        matrix = np.asarray(result["confusion_matrix"])
        image = ax.imshow(matrix, cmap="Blues")
        ax.set_title(title)
        ax.set_xlabel("Dự đoán")
        ax.set_ylabel("Nhãn vàng")
        names = [CLASS_NAMES.get(label, label) for label in labels]
        ax.set_xticks(range(len(labels)), names, rotation=30, ha="right")
        ax.set_yticks(range(len(labels)), names)
        threshold = matrix.max() / 2
        for i in range(matrix.shape[0]):
            for j in range(matrix.shape[1]):
                ax.text(j, i, str(matrix[i, j]), ha="center", va="center",
                        color="white" if matrix[i, j] > threshold else "#1b1b1b")
        fig.colorbar(image, ax=ax, shrink=0.82, label="Số mẫu")
    fig.suptitle("Ma trận nhầm lẫn — sender_type (TF-IDF)", fontsize=14)
    fig.savefig(OUT / "figures" / "sender_type_holdout_confusion.png", dpi=180)
    plt.close(fig)


def create_kappa_figure(dev_frame):
    series = [
        ("TF-IDF, dev", "dev", "TF-IDF, CV nhóm (mẫu ghép cặp)", "paired common subset"),
        ("Qwen 3B v3, dev", "dev", "Qwen 3B v3", "paired common subset"),
        ("TF-IDF, holdout cũ", "holdout_old", "TF-IDF", "unweighted"),
        ("TF-IDF, v3 không trọng số", "holdout_v3", "TF-IDF", "unweighted"),
        ("TF-IDF, v3 nội dung", "holdout_v3", "TF-IDF", "unique_content_pool"),
        ("TF-IDF, v3 tần suất", "holdout_v3", "TF-IDF", "transaction_frequency_weighted"),
    ]
    fields = FIELDS
    centers = np.arange(len(fields))
    width = 0.13
    fig, ax = plt.subplots(figsize=(15, 7), constrained_layout=True)
    colors = ["#2864a5", "#e07a2d", "#66994d", "#8656a4", "#42a7a1", "#c94c4c"]
    for index, (label, split, system, estimand) in enumerate(series):
        heights, lower, upper = [], [], []
        for field in fields:
            row = dev_frame.loc[
                dev_frame["field"].eq(field)
                & dev_frame["split"].eq(split)
                & dev_frame["system"].eq(system)
                & dev_frame["estimand"].eq(estimand)
            ].iloc[0]
            heights.append(row["kappa"])
            lower.append(row["kappa"] - row["kappa_ci_low"])
            upper.append(row["kappa_ci_high"] - row["kappa"])
        offset = (index - (len(series) - 1) / 2) * width
        ax.bar(centers + offset, heights, width, label=label, color=colors[index],
               yerr=np.array([lower, upper]), capsize=2, error_kw={"elinewidth": 0.8})
    ax.set_xticks(centers, [FIELD_NAMES[field] for field in fields])
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Cohen's κ (95% CI)")
    ax.set_title("κ theo trường và tập đánh giá")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(ncols=2, fontsize=9, loc="upper center", bbox_to_anchor=(0.5, -0.10))
    ax.text(
        0.01, 0.99,
        "Dev: mẫu ghép cặp n=494; holdout cũ n=200; holdout v3 n=300. "
        "Ước lượng có trọng số chỉ áp dụng cho v3.",
        transform=ax.transAxes, ha="left", va="top", fontsize=9,
        bbox={"facecolor": "white", "alpha": 0.8, "edgecolor": "none"},
    )
    fig.savefig(OUT / "figures" / "kappa_comparison_by_split.png", dpi=180)
    plt.close(fig)


def generate_rules_and_hybrid():
    old_rules = load_json(ROOT / "reports" / "org_rule_precision.json")
    v3 = load_json(ROOT / "outputs" / "hybrid_v3_result_v1" / "hybrid_v3_metrics.json")
    rows = []
    for result in old_rules["results"]:
        rows.append({
            "version": "v2 historical balanced candidate sample",
            "rule": result["rule"], "n_matched": result["n"],
            "true_to_chuc": result["tp"], "false_to_chuc": result["fp"],
            "precision": result["precision"],
            "precision_ci_low": result["precision_ci95_wilson"][0],
            "precision_ci_high": result["precision_ci95_wilson"][1],
        })
    for rule, result in v3["rule_statistics"]["adjudicated"].items():
        if rule == "impact":
            continue
        ci = result["precision_ci95_wilson"]
        rows.append({
            "version": "v3 adjudicated holdout; expanded applied rules",
            "rule": rule, "n_matched": result["matched_rows"],
            "true_to_chuc": result["true_to_chuc"],
            "false_to_chuc": result["false_to_chuc"],
            "precision": result["precision"],
            "precision_ci_low": ci[0], "precision_ci_high": ci[1],
        })
    write_csv(pd.DataFrame(rows), "organization_rule_precision.csv")

    old_hybrid = load_json(ROOT / "hybrid_org_rule_result_v1" / "hybrid_metrics.json")
    old_impact = {
        "version": "old holdout v1",
        "rows_matched": old_hybrid["n_rows_fired"],
        "labels_changed": old_hybrid["n_rows_changed_by_rules"],
        "errors_corrected": old_hybrid["changed_baseline_wrong_to_correct"],
        "correct_predictions_made_wrong": old_hybrid["changed_baseline_correct_to_wrong"],
        "changed_but_still_wrong": (
            old_hybrid["n_rows_changed_by_rules"]
            - old_hybrid["changed_baseline_wrong_to_correct"]
            - old_hybrid["changed_baseline_correct_to_wrong"]
        ),
    }
    new_impact = v3["rule_statistics"]["adjudicated"]["impact"]
    hybrid_rows = [old_impact, {
        "version": "v3 adjudicated holdout",
        "rows_matched": new_impact["rule_matched_rows_any"],
        "labels_changed": new_impact["labels_changed"],
        "errors_corrected": new_impact["errors_corrected"],
        "correct_predictions_made_wrong": new_impact["correct_predictions_made_wrong"],
        "changed_but_still_wrong": new_impact["changed_but_still_wrong"],
    }]
    write_csv(pd.DataFrame(hybrid_rows), "hybrid_rule_impact.csv")


def write_summary():
    text = [
        "# Tổng hợp kết quả gán nhãn",
        "",
        "Các bảng và hình trong thư mục này được dựng từ nhãn/schema và các kết quả đã lưu; "
        "không huấn luyện lại holdout.",
        "",
        "## Tệp mới",
        "",
        "- `label_schema_and_distribution.csv` / `.md`: 3 trường, định nghĩa lớp v2/v3 và phân bố ở dev, holdout cũ, holdout v3.",
        "- `dev_grouped_5fold_cv.csv`: CV thường và CV nhóm 5-fold, có CI bootstrap.",
        "- `kappa_comparison.csv`: κ và CI trên dev/holdout cũ/holdout v3, gồm các estimand có trọng số.",
        "- `holdout_metrics_by_field.csv`: accuracy, κ, macro-F1 và CI theo trường/tập/estimand.",
        "- `holdout_per_class_f1.csv`: F1 từng lớp và CI bootstrap; support bằng trọng số có cột riêng.",
        "- `sender_type_confusion_matrices.csv`: ma trận đếm dạng dài; hình tương ứng ở `figures/sender_type_holdout_confusion.png`.",
        "- `organization_rule_precision.csv`: precision luật tổ chức với Wilson CI.",
        "- `hybrid_rule_impact.csv`: số dòng khớp, đổi nhãn, sửa đúng và sửa sai.",
        "- `figures/kappa_comparison_by_split.png`: biểu đồ κ theo ba trường và các tập đánh giá.",
        "",
        "## Tệp có thể dùng lại",
        "",
        "- [Báo cáo holdout cũ](../../../holdout_result_v1/holdout_result.md)",
        "- [Báo cáo holdout v3](../../labeling/holdout_v3_evaluation.md)",
        "- [Precision luật lịch sử](../org_rule_precision.md)",
        "- [Kết quả hybrid holdout cũ](../../../hybrid_org_rule_result_v1/hybrid_result.md)",
        "- [Kết quả hybrid v3](../../../outputs/hybrid_v3_result_v1/hybrid_v3_result.md)",
        "",
        "## Lưu ý diễn giải",
        "",
        "- Dev loại dòng `review_status=needs_review`; CV nhóm đã được chạy lại thành `cv_grouped_v2`, "
        "không ghi đè `cv_grouped_v1`. Kết quả paired dev đã được chạy lại thành `paired_v2`.",
        "- CI F1 theo lớp trong bảng holdout được bootstrap trên các dự đoán lưu sẵn; v3 có trọng số "
        "được bootstrap theo các tầng lấy mẫu. Đây là bất định do lấy mẫu, không phải biến thiên do huấn luyện lại.",
        "- Holdout cũ dùng nhãn/schema v2; holdout v3 dùng nhãn/schema v3. Định nghĩa `sender_type=khong_ro` "
        "được mở rộng ở v3, nên so sánh phân bố lớp giữa hai holdout cần lưu ý thay đổi này.",
        "- Precision v2 là mẫu ứng viên cân bằng lịch sử; v3 dùng holdout và bộ regex mở rộng đã được xác nhận. "
        "Không so sánh trực tiếp precision giữa hai phiên bản như thể cùng luật/cùng mẫu.",
        "- Hybrid v3 có 22 dòng khớp ít nhất một luật, 3 dòng đổi nhãn, 3 lỗi được sửa, không có dự đoán đúng bị đổi thành sai.",
        "",
    ]
    (OUT / "README.md").write_text("\n".join(text), encoding="utf-8")


def main():
    if OUT.exists():
        sys.exit(f"'{OUT}' đã tồn tại; từ chối ghi đè.")
    (OUT / "figures").mkdir(parents=True)
    v3 = generate_label_schema()
    dev_frame, _ = generate_cv_and_dev()
    generate_holdout_tables(v3)
    create_kappa_figure(dev_frame)
    generate_rules_and_hybrid()
    write_summary()
    print(f"Đã tạo bảng/hình trong {OUT}")


if __name__ == "__main__":
    main()
