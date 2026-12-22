#!/usr/bin/env python3
"""Đánh giá holdout một lần cho baseline lai: luật tổ chức + TF-IDF/LogReg.

Quy trình:
  1. Fit TF-IDF + Logistic Regression trên dữ liệu phát triển (tham số cố định,
     dùng lại make_model() của 09_holdout_eval.py).
  2. Dự đoán holdout bằng TF-IDF (baseline).
  3. Nếu nội dung khớp một trong các luật cong_ty / tnhh / ctcp thì ép nhãn
     thành to_chuc (baseline lai). Các dòng còn lại giữ dự đoán TF-IDF.
  4. Báo Accuracy, Cohen's kappa, Macro-F1 + CI 95% bootstrap cho cả hai mô hình,
     CI bootstrap ghép cặp cho chênh lệch (lai trừ baseline), F1 theo lớp,
     ma trận nhầm lẫn, số dòng bị luật ghi đè và precision từng luật trên holdout.

Script TỪ CHỐI chạy nếu thư mục kết quả đã tồn tại (chỉ chạy một lần).

Ví dụ:
  python src/12_hybrid_org_rule_eval.py --dev hand_eval_v2.csv \
      --test hand_eval_v2_filled.csv --text-col content \
      --out hybrid_org_rule_result_v1
"""
import argparse
import importlib.util
import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (accuracy_score, cohen_kappa_score,
                             confusion_matrix, f1_score,
                             precision_recall_fscore_support)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# --- Dùng lại các hàm của baseline gốc để bảo đảm cùng cấu hình -------------
_BASE = Path(__file__).with_name("09_holdout_eval.py")
_spec = importlib.util.spec_from_file_location("base09", _BASE)
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

FIELD = "sender_type"
ORG_LABEL = "to_chuc"
SEED = 42
N_BOOT = 10_000

# Các luật được giữ lại sau khi chấm precision (50/50 mẫu mỗi luật).
# LƯU Ý: mẫu regex dưới đây là giả định. Hãy thay bằng đúng định nghĩa đã dùng
# khi tạo org_rule_precision.json, nếu khác.
RULES = {
    "cong_ty": r"\bcong ty\b|\bcty\b",
    "tnhh": r"\btnhh\b|\btrach nhiem huu han\b",
    "ctcp": r"\bctcp\b|\bcong ty co phan\b",
}


def fold(s: str) -> str:
    """Chuẩn hóa, bỏ dấu tiếng Việt để luật không phụ thuộc cách gõ dấu."""
    s = base.norm_text(s)
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d")


def rule_hits(texts) -> pd.DataFrame:
    folded = pd.Series(texts).map(fold)
    return pd.DataFrame({k: folded.str.contains(p, regex=True)
                         for k, p in RULES.items()}).reset_index(drop=True)


def metrics(y, p, labels):
    return dict(
        accuracy=accuracy_score(y, p),
        kappa=cohen_kappa_score(y, p, labels=labels),
        macro_f1=f1_score(y, p, labels=labels, average="macro", zero_division=0),
    )


def paired_boot(y, p_base, p_hyb, labels, rng):
    """Bootstrap một lần cho cả hai mô hình trên cùng chỉ số mẫu."""
    n = len(y)
    keys = ("accuracy", "kappa", "macro_f1")
    out = {m: {k: [] for k in keys} for m in ("base", "hyb", "diff")}
    for _ in range(N_BOOT):
        i = rng.integers(0, n, n)
        mb = metrics(y[i], p_base[i], labels)
        mh = metrics(y[i], p_hyb[i], labels)
        for k in keys:
            out["base"][k].append(mb[k])
            out["hyb"][k].append(mh[k])
            out["diff"][k].append(mh[k] - mb[k])
    ci = lambda x: [float(np.nanpercentile(x, 2.5)), float(np.nanpercentile(x, 97.5))]
    return {m: {k: ci(v) for k, v in d.items()} for m, d in out.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", required=True)
    ap.add_argument("--test", required=True, help="holdout ĐÃ chấm tay")
    ap.add_argument("--text-col", default=None)
    ap.add_argument("--out", required=True, help="thư mục kết quả (phải chưa tồn tại)")
    args = ap.parse_args()

    out = Path(args.out)
    if out.exists():
        sys.exit(f"'{out}' đã tồn tại. Holdout chỉ được chạy một lần; từ chối ghi đè.")

    dev, test = pd.read_csv(args.dev), pd.read_csv(args.test)
    text_col = base.pick_text_col(dev, args.text_col)
    for name, d in (("dev", dev), ("test", test)):
        for c in (FIELD, text_col):
            if c not in d.columns:
                sys.exit(f"Thiếu cột '{c}' trong {name}.")

    d = base.clean(dev, FIELD, text_col)
    t = base.clean(test, FIELD, text_col).reset_index(drop=True)
    if ORG_LABEL not in set(d[FIELD]):
        sys.exit(f"Nhãn '{ORG_LABEL}' không có trong dev. Nhãn hiện có: {sorted(set(d[FIELD]))}")

    model = base.make_model().fit(d[text_col].astype(str), d[FIELD])
    p_base = np.asarray(model.predict(t[text_col].astype(str)), dtype=object)

    hits = rule_hits(t[text_col].astype(str))
    fired = hits.any(axis=1).values
    p_hyb = p_base.copy()
    p_hyb[fired] = ORG_LABEL

    y = t[FIELD].values.astype(object)
    labels = sorted(set(d[FIELD]) | set(t[FIELD]))
    m_base, m_hyb = metrics(y, p_base, labels), metrics(y, p_hyb, labels)
    ci = paired_boot(y, p_base, p_hyb, labels, np.random.default_rng(SEED))

    rule_prec = {}
    for k in RULES:
        h = hits[k].values
        rule_prec[k] = dict(n_fired=int(h.sum()),
                            n_correct=int((y[h] == ORG_LABEL).sum()),
                            precision=float((y[h] == ORG_LABEL).mean()) if h.any() else None)
    changed = fired & (p_base != ORG_LABEL)
    changed_good = int((changed & (y == ORG_LABEL)).sum())
    changed_bad = int((changed & (y != ORG_LABEL) & (y == p_base)).sum())

    def per_class(p):
        a, b, c, s = precision_recall_fscore_support(y, p, labels=labels, zero_division=0)
        return [dict(label=l, precision=float(i), recall=float(j), f1=float(k),
                     support=int(m)) for l, i, j, k, m in zip(labels, a, b, c, s)]

    result = dict(
        seed=SEED, n_boot=N_BOOT, field=FIELD, text_col=text_col, rules=RULES,
        n_train=len(d), n_test=len(t), labels=labels,
        baseline=dict(**m_base, ci95=ci["base"], per_class=per_class(p_base),
                      confusion_matrix=confusion_matrix(y, p_base, labels=labels).tolist()),
        hybrid=dict(**m_hyb, ci95=ci["hyb"], per_class=per_class(p_hyb),
                    confusion_matrix=confusion_matrix(y, p_hyb, labels=labels).tolist()),
        diff_hybrid_minus_baseline=dict(
            point={k: m_hyb[k] - m_base[k] for k in m_base}, ci95_paired=ci["diff"]),
        rules_on_holdout=rule_prec,
        n_rows_fired=int(fired.sum()),
        n_rows_changed_by_rules=int(changed.sum()),
        changed_baseline_wrong_to_correct=changed_good,
        changed_baseline_correct_to_wrong=changed_bad,
    )

    f = base.fmt
    md = ["# Kết quả holdout: baseline lai (luật tổ chức + TF-IDF)", "",
          f"Trường: `{FIELD}`, n_train={len(d)}, n_test={len(t)}", "",
          "| Chỉ số | Baseline TF-IDF | 95% CI | Lai | 95% CI | Chênh lệch | 95% CI ghép cặp |",
          "|---|---:|---|---:|---|---:|---|"]
    for k, name in (("accuracy", "Accuracy"), ("kappa", "Cohen's κ"),
                    ("macro_f1", "Macro-F1")):
        md.append(f"| {name} | {f(m_base[k])} | {f(ci['base'][k][0])}–{f(ci['base'][k][1])} "
                  f"| {f(m_hyb[k])} | {f(ci['hyb'][k][0])}–{f(ci['hyb'][k][1])} "
                  f"| {f(m_hyb[k]-m_base[k])} | {f(ci['diff'][k][0])}–{f(ci['diff'][k][1])} |")
    md += ["", f"Số dòng khớp luật: {fired.sum()}; số dòng bị đổi nhãn so với baseline: "
               f"{changed.sum()} (sai thành đúng: {changed_good}; đúng thành sai: {changed_bad}).",
           "", "| Luật | Số dòng khớp | Đúng | Precision |", "|---|---:|---:|---:|"]
    for k, v in rule_prec.items():
        pr = f(v["precision"]) if v["precision"] is not None else "n/a"
        md.append(f"| {k} | {v['n_fired']} | {v['n_correct']} | {pr} |")
    for title, p in (("Baseline TF-IDF", p_base), ("Lai", p_hyb)):
        md += ["", f"## Theo lớp: {title}", "",
               "| Lớp | Precision | Recall | F1 | Support |", "|---|---:|---:|---:|---:|"]
        md += [f"| {c['label']} | {f(c['precision'])} | {f(c['recall'])} | "
               f"{f(c['f1'])} | {c['support']} |" for c in per_class(p)]
    md.append("")

    out.mkdir(parents=True)
    (out / "hybrid_metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "hybrid_result.md").write_text("\n".join(md), encoding="utf-8")
    pred = t[[c for c in t.columns if c in ("id", "ID", text_col)]].copy()
    pred["gold"], pred["pred_tfidf"], pred["pred_hybrid"] = y, p_base, p_hyb
    pred["rule_fired"] = fired
    pred.to_csv(out / "hybrid_predictions.csv", index=False, encoding="utf-8-sig")
    print("\n".join(md))
    print(f"\nĐã ghi kết quả vào {out}/")


if __name__ == "__main__":
    main()
