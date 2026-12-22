#!/usr/bin/env python3
"""Đánh giá holdout một lần cho baseline TF-IDF ký tự + Logistic Regression.

Quy trình:
  1. Fit trên toàn bộ dữ liệu phát triển (hand_eval_v2.csv), tham số cố định
     giống 08_tfidf_baseline.py (KHÔNG tinh chỉnh).
  2. Dự đoán holdout đã chấm tay (file đã lưu dưới tên mới).
  3. Báo accuracy, Cohen's kappa, macro-F1 + CI 95% bootstrap (10.000 lần),
     F1 theo lớp, ma trận nhầm lẫn, tỉ lệ nội dung trùng giữa holdout và dev.

Script TỪ CHỐI chạy nếu thư mục kết quả đã tồn tại, để bảo đảm chỉ chạy một lần.

Ví dụ:
  python 09_holdout_eval.py --dev hand_eval_v2.csv \
      --test hand_eval_v2_test_labeled.csv --text-col content \
      --out holdout_result_v1
"""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, cohen_kappa_score,
                             confusion_matrix, f1_score,
                             precision_recall_fscore_support)
from sklearn.pipeline import make_pipeline

FIELDS = ["sender_type", "content_type", "nhac_dia_danh"]
SEED = 42
N_BOOT = 10_000
TEXT_CANDIDATES = ["content", "noi_dung", "text", "description", "dien_giai"]


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = re.sub(r"\d+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def pick_text_col(df: pd.DataFrame, given: str | None) -> str:
    if given:
        if given not in df.columns:
            sys.exit(f"Không thấy cột văn bản '{given}'. Cột hiện có: {list(df.columns)}")
        return given
    for c in TEXT_CANDIDATES:
        if c in df.columns:
            return c
    sys.exit(f"Không đoán được cột văn bản. Dùng --text-col. Cột hiện có: {list(df.columns)}")


def clean(df: pd.DataFrame, field: str, text_col: str) -> pd.DataFrame:
    d = df.copy()
    if "needs_review" in d.columns:
        flag = d["needs_review"].astype(str).str.strip().str.lower()
        d = d[~flag.isin(["1", "true", "yes", "y", "x"])]
    d = d[d[field].notna() & (d[field].astype(str).str.strip() != "")]
    d = d[d[text_col].notna()]
    d[field] = d[field].astype(str).str.strip()
    return d


def make_model() -> object:
    return make_pipeline(
        TfidfVectorizer(analyzer="char", ngram_range=(2, 5), min_df=2,
                        sublinear_tf=True),
        LogisticRegression(class_weight="balanced", max_iter=2000),
    )


def boot_ci(y_true, y_pred, labels, rng):
    n = len(y_true)
    yt, yp = np.asarray(y_true), np.asarray(y_pred)
    kap, f1s = [], []
    for _ in range(N_BOOT):
        idx = rng.integers(0, n, n)
        a, b = yt[idx], yp[idx]
        kap.append(cohen_kappa_score(a, b, labels=labels))
        f1s.append(f1_score(a, b, labels=labels, average="macro",
                            zero_division=0))
    kap, f1s = np.array(kap), np.array(f1s)
    q = lambda x: [float(np.nanpercentile(x, 2.5)), float(np.nanpercentile(x, 97.5))]
    return q(kap), q(f1s), int(np.isnan(kap).sum())


def fmt(x):
    return f"{x:.3f}".replace(".", ",")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", required=True)
    ap.add_argument("--test", required=True, help="holdout ĐÃ chấm tay (tên mới)")
    ap.add_argument("--text-col", default=None)
    ap.add_argument("--out", required=True, help="thư mục kết quả (phải chưa tồn tại)")
    args = ap.parse_args()

    out = Path(args.out)
    if out.exists():
        sys.exit(f"'{out}' đã tồn tại. Holdout chỉ được chạy một lần; từ chối ghi đè.")

    dev = pd.read_csv(args.dev)
    test = pd.read_csv(args.test)
    text_col = pick_text_col(dev, args.text_col)
    if text_col not in test.columns:
        sys.exit(f"Holdout không có cột '{text_col}'.")

    for f in FIELDS:
        for name, d in (("dev", dev), ("test", test)):
            if f not in d.columns:
                sys.exit(f"Thiếu cột nhãn '{f}' trong {name}.")
    n_filled = {f: int(test[f].notna().sum()) for f in FIELDS}
    if min(n_filled.values()) == 0:
        sys.exit(f"Holdout chưa được chấm tay (số nhãn đã điền: {n_filled}).")

    rng = np.random.default_rng(SEED)
    result = {"seed": SEED, "n_boot": N_BOOT, "text_col": text_col, "fields": {}}
    pred_frames, md = [], ["# Kết quả holdout: TF-IDF + Logistic Regression", ""]

    dev_norm_all = set(dev[text_col].dropna().map(norm_text))

    for f in FIELDS:
        d, t = clean(dev, f, text_col), clean(test, f, text_col)
        model = make_model().fit(d[text_col].astype(str), d[f])
        pred = model.predict(t[text_col].astype(str))
        labels = sorted(set(d[f]) | set(t[f]))
        unseen = sorted(set(t[f]) - set(d[f]))

        acc = accuracy_score(t[f], pred)
        kap = cohen_kappa_score(t[f], pred, labels=labels)
        mf1 = f1_score(t[f], pred, labels=labels, average="macro", zero_division=0)
        kci, fci, n_nan = boot_ci(t[f].values, pred, labels, rng)

        p, r, f1c, sup = precision_recall_fscore_support(
            t[f], pred, labels=labels, zero_division=0)
        per_class = [dict(label=l, precision=float(a), recall=float(b),
                          f1=float(c), support=int(s))
                     for l, a, b, c, s in zip(labels, p, r, f1c, sup)]
        cm = confusion_matrix(t[f], pred, labels=labels)

        overlap = float(t[text_col].map(norm_text).isin(dev_norm_all).mean())

        result["fields"][f] = dict(
            n_train=len(d), n_test=len(t), accuracy=float(acc), kappa=float(kap),
            kappa_ci95=kci, macro_f1=float(mf1), macro_f1_ci95=fci,
            bootstrap_nan_kappa=n_nan, labels=labels,
            labels_unseen_in_train=unseen, per_class=per_class,
            confusion_matrix=cm.tolist(), exact_dup_rate_vs_dev=overlap)

        tmp = t[[c for c in t.columns if c in ("id", "ID", text_col)]].copy()
        tmp["field"], tmp["gold"], tmp["pred"] = f, t[f].values, pred
        pred_frames.append(tmp)

        md += [f"## `{f}` (n_train={len(d)}, n_test={len(t)})", "",
               "| Chỉ số | Giá trị | 95% CI |", "|---|---:|---|",
               f"| Accuracy | {fmt(acc)} | |",
               f"| Cohen's κ | {fmt(kap)} | {fmt(kci[0])}–{fmt(kci[1])} |",
               f"| Macro-F1 | {fmt(mf1)} | {fmt(fci[0])}–{fmt(fci[1])} |", "",
               f"Tỉ lệ dòng holdout có nội dung (chuẩn hóa) trùng với dev: "
               f"{overlap*100:.1f}%".replace(".", ","), ""]
        if unseen:
            md += [f"Lớp có trong holdout nhưng không có trong dev: {unseen}", ""]
        md += ["| Lớp | Precision | Recall | F1 | Support |", "|---|---:|---:|---:|---:|"]
        md += [f"| {c['label']} | {fmt(c['precision'])} | {fmt(c['recall'])} | "
               f"{fmt(c['f1'])} | {c['support']} |" for c in per_class]
        md += [""]

    out.mkdir(parents=True)
    (out / "holdout_metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "holdout_result.md").write_text("\n".join(md), encoding="utf-8")
    pd.concat(pred_frames).to_csv(out / "holdout_predictions.csv",
                                  index=False, encoding="utf-8-sig")
    print("\n".join(md))
    print(f"\nĐã ghi kết quả vào {out}/")


if __name__ == "__main__":
    main()
