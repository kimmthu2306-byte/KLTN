"""5-fold character TF-IDF + logistic regression baseline for hand-evaluated labels."""
from pathlib import Path
from typing import TypedDict

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline


ROOT = Path(__file__).resolve().parents[1]
HAND_PATH = ROOT / "data" / "labeling" / "hand_eval_v2.csv"
OUTPUT_PATH = ROOT / "reports" / "labeling_tfidf_baseline_v1.md"
FIELDS = ("sender_type", "content_type", "nhac_dia_danh")
N_SPLITS = 5
CV_SEED = 42
BOOTSTRAP_REPLICATES = 10_000
BOOTSTRAP_SEED = 20261209


class FieldResult(TypedDict):
    n: int
    excluded: int
    classes: dict[str, int]
    kappa: float
    kappa_ci: tuple[float, float]
    macro_f1: float
    macro_f1_ci: tuple[float, float]


def metrics(y_true: np.ndarray, y_pred: np.ndarray, n_classes: int) -> tuple[float, float]:
    confusion = np.bincount(
        y_true * n_classes + y_pred,
        minlength=n_classes * n_classes,
    ).reshape(n_classes, n_classes)
    n = int(confusion.sum())
    observed = float(np.trace(confusion) / n)
    expected = float(
        np.dot(confusion.sum(axis=0), confusion.sum(axis=1)) / (n * n)
    )
    kappa = (observed - expected) / (1 - expected) if expected < 1 else float("nan")

    f1_scores = []
    for label in range(n_classes):
        true_positive = int(confusion[label, label])
        false_positive = int(confusion[:, label].sum() - true_positive)
        false_negative = int(confusion[label, :].sum() - true_positive)
        if true_positive + false_positive + false_negative == 0:
            continue
        precision = (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else 0.0
        )
        recall = (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 0.0
        )
        f1_scores.append(
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
    macro_f1 = float(np.mean(f1_scores)) if f1_scores else float("nan")
    return kappa, macro_f1


def bootstrap_intervals(
    y_true: np.ndarray, y_pred: np.ndarray, n_classes: int, seed: int
) -> tuple[tuple[float, float], tuple[float, float]]:
    rng = np.random.default_rng(seed)
    n = len(y_true)
    samples = np.empty((BOOTSTRAP_REPLICATES, 2), dtype=float)
    for replicate in range(BOOTSTRAP_REPLICATES):
        indices = rng.integers(0, n, size=n)
        samples[replicate] = metrics(
            y_true[indices],
            y_pred[indices],
            n_classes,
        )

    intervals = []
    for column in range(samples.shape[1]):
        finite = samples[np.isfinite(samples[:, column]), column]
        if finite.size == 0:
            intervals.append((float("nan"), float("nan")))
        else:
            low, high = np.percentile(finite, [2.5, 97.5])
            intervals.append((float(low), float(high)))
    return intervals[0], intervals[1]


def make_pipeline() -> Pipeline:
    return Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    analyzer="char",
                    ngram_range=(2, 5),
                    min_df=2,
                    sublinear_tf=True,
                ),
            ),
            (
                "logistic_regression",
                LogisticRegression(
                    class_weight="balanced",
                    max_iter=2000,
                    random_state=CV_SEED,
                ),
            ),
        ]
    )


def format_metric(value: float) -> str:
    return f"{value:.3f}" if np.isfinite(value) else "NA"


def format_interval(interval: tuple[float, float]) -> str:
    low, high = interval
    if not np.isfinite(low) or not np.isfinite(high):
        return "NA"
    return f"{low:.3f}–{high:.3f}"


def run_field(
    hand: pd.DataFrame, field: str, field_index: int
) -> FieldResult:
    eligible = hand.loc[
        hand["review_status"].ne("needs_review")
        & hand[field].str.strip().ne("")
    ].copy()
    labels = eligible[field].astype(str).to_numpy()
    texts = eligible["text"].astype(str).to_numpy()
    classes = sorted(set(labels))
    class_counts = {
        str(label): int(count)
        for label, count in eligible[field].value_counts().items()
    }

    if len(labels) < N_SPLITS:
        raise ValueError(f"{field}: only {len(labels)} labeled rows for {N_SPLITS}-fold CV")
    if min(class_counts.values()) < N_SPLITS:
        raise ValueError(
            f"{field}: stratified {N_SPLITS}-fold CV requires at least "
            f"{N_SPLITS} examples per class; counts are {class_counts}"
        )

    class_to_index = {label: index for index, label in enumerate(classes)}
    y_true = np.fromiter(
        (class_to_index[label] for label in labels),
        dtype=np.int64,
        count=len(labels),
    )
    cv = StratifiedKFold(
        n_splits=N_SPLITS,
        shuffle=True,
        random_state=CV_SEED,
    )
    predictions = cross_val_predict(
        make_pipeline(),
        texts,
        labels,
        cv=cv,
        method="predict",
        n_jobs=1,
    )
    y_pred = np.fromiter(
        (class_to_index[label] for label in predictions),
        dtype=np.int64,
        count=len(predictions),
    )

    kappa, macro_f1 = metrics(y_true, y_pred, len(classes))
    kappa_ci, macro_f1_ci = bootstrap_intervals(
        y_true,
        y_pred,
        len(classes),
        BOOTSTRAP_SEED + field_index,
    )
    return {
        "n": len(labels),
        "excluded": len(hand) - len(labels),
        "classes": class_counts,
        "kappa": kappa,
        "kappa_ci": kappa_ci,
        "macro_f1": macro_f1,
        "macro_f1_ci": macro_f1_ci,
    }


def build_report(hand: pd.DataFrame) -> str:
    required = {"text", "review_status", *FIELDS}
    missing = required.difference(hand.columns)
    if missing:
        raise ValueError(f"hand_eval_v2.csv is missing columns: {sorted(missing)}")

    results: list[tuple[str, FieldResult]] = []
    for index, field in enumerate(FIELDS):
        result = run_field(hand, field, index)
        results.append((field, result))

    lines = [
        "# TF-IDF + Logistic Regression baseline",
        "",
        "## Dữ liệu và phương pháp",
        "",
        "- Chỉ đọc `data/labeling/hand_eval_v2.csv`; loại hàng `needs_review` và nhãn mục tiêu trống.",
        f"- Cross-validation phân tầng {N_SPLITS} folds, shuffle, `random_state={CV_SEED}`; vectorizer được fit bên trong từng fold.",
        "- TF-IDF ký tự với n-gram 2–5, `min_df=2`, `sublinear_tf=True`.",
        "- Logistic Regression với `class_weight=balanced`, `max_iter=2000`.",
        f"- Điểm là dự đoán out-of-fold gộp. CI 95% percentile bootstrap trên các cặp nhãn–dự đoán OOF, {BOOTSTRAP_REPLICATES:,} lần; seed gốc `{BOOTSTRAP_SEED}`. CI không bao gồm biến thiên do huấn luyện lại trên các tập bootstrap.",
        "",
        "## Kết quả",
        "",
        "| Trường | n | Cohen's κ (95% CI) | Macro-F1 (95% CI) | Số mẫu theo lớp |",
        "|---|---:|---:|---:|---|",
    ]
    for field, result in results:
        class_counts = ", ".join(
            f"`{label}`: {count}"
            for label, count in result["classes"].items()
        )
        lines.append(
            f"| `{field}` | {result['n']} | "
            f"{format_metric(result['kappa'])} "
            f"({format_interval(result['kappa_ci'])}) | "
            f"{format_metric(result['macro_f1'])} "
            f"({format_interval(result['macro_f1_ci'])}) | "
            f"{class_counts} |"
        )
    lines.extend(
        [
            "",
            f"Tổng số hàng đầu vào: n={len(hand)}. Số hàng bị loại cho từng trường được tính theo nhãn trống hoặc `needs_review`; xem n của từng trường trong bảng.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    if OUTPUT_PATH.exists():
        raise SystemExit(f"Refusing to overwrite existing output: {OUTPUT_PATH}")
    if not HAND_PATH.is_file():
        raise SystemExit(f"Input file not found: {HAND_PATH}")

    hand = pd.read_csv(
        HAND_PATH,
        encoding="utf-8-sig",
        dtype=str,
        keep_default_na=False,
    )
    report = build_report(hand)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("x", encoding="utf-8", newline="\n") as output:
        output.write(report)
    print(f"Results written: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
