#!/usr/bin/env python3
"""CV 5-fold có nhóm theo nội dung chuẩn hóa, so với CV stratified thường.

Mục đích: kiểm tra rò rỉ do nội dung trùng/gần trùng giữa train và validation.
Cấu hình mô hình giống 08_tfidf_baseline.py (TF-IDF ký tự 2-5, min_df=2,
sublinear_tf, LogReg balanced, max_iter=2000). Không tinh chỉnh tham số.
Loại các hàng review_status=needs_review (hoặc cờ needs_review bật).

Ví dụ:
  python 10_grouped_cv.py --dev hand_eval_v2.csv --text-col content --out cv_grouped_v1
Kết quả OOF dạng dài (id, field, gold, pred) để dùng tiếp với 11_paired_bootstrap.py.
Từ chối ghi đè thư mục kết quả.
"""
import argparse, json, re, sys, unicodedata
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold
from sklearn.pipeline import make_pipeline

FIELDS = ["sender_type", "content_type", "nhac_dia_danh"]
SEED, N_FOLDS = 42, 5
TEXT_CANDIDATES = ["content", "noi_dung", "text", "description", "dien_giai"]
ID_CANDIDATES = ["content_id", "id", "ID", "Id", "row_id"]


def norm_text(s):
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = re.sub(r"\d+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def metrics(yt, yp, K):
    """kappa và macro-F1 (trung bình trên lớp xuất hiện trong nhãn tay hoặc dự đoán)."""
    cm = np.bincount(yt * K + yp, minlength=K * K).reshape(K, K).astype(float)
    n = cm.sum()
    row, col, tp = cm.sum(1), cm.sum(0), np.diag(cm)
    po, pe = tp.sum() / n, (row * col).sum() / n ** 2
    kappa = (po - pe) / (1 - pe) if pe < 1 else np.nan
    den = row + col
    present = den > 0
    f1 = np.where(present, 2 * tp / np.where(den == 0, 1, den), 0)
    return kappa, f1[present].mean()


def boot(yt, yp, K, n_boot, rng):
    n = len(yt)
    out = np.empty((n_boot, 2))
    for i in range(n_boot):
        idx = rng.integers(0, n, n)
        out[i] = metrics(yt[idx], yp[idx], K)
    lo, hi = np.nanpercentile(out, [2.5, 97.5], axis=0)
    return lo, hi


def make_model():
    return make_pipeline(
        TfidfVectorizer(analyzer="char", ngram_range=(2, 5), min_df=2, sublinear_tf=True),
        LogisticRegression(class_weight="balanced", max_iter=2000))


def oof(texts, y, splitter, groups=None):
    pred = np.empty(len(y), dtype=object)
    dup = []
    norm = texts.map(norm_text).values
    for tr, va in splitter.split(texts, y, groups):
        m = make_model().fit(texts.iloc[tr], y[tr])
        pred[va] = m.predict(texts.iloc[va])
        dup.append(np.isin(norm[va], norm[tr]).mean())
    return pred, float(np.mean(dup))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", required=True)
    ap.add_argument("--text-col", default=None)
    ap.add_argument("--id-col", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n-boot", type=int, default=10_000)
    a = ap.parse_args()

    out = Path(a.out)
    if out.exists():
        sys.exit(f"'{out}' đã tồn tại; từ chối ghi đè.")
    df = pd.read_csv(a.dev)
    tc = a.text_col or next((c for c in TEXT_CANDIDATES if c in df.columns), None)
    if tc is None or tc not in df.columns:
        sys.exit(f"Dùng --text-col. Cột hiện có: {list(df.columns)}")
    ic = a.id_col or next((c for c in ID_CANDIDATES if c in df.columns), None)
    if ic is None:
        df["_id"] = np.arange(len(df)); ic = "_id"
        print("Cảnh báo: không có cột ID, dùng chỉ số dòng.")
    if "review_status" in df.columns:
        status = df["review_status"].astype(str).str.strip().str.lower()
        df = df[status.ne("needs_review")]
    if "needs_review" in df.columns:
        flag = df["needs_review"].astype(str).str.strip().str.lower()
        df = df[~flag.isin(["1", "true", "yes", "y", "x"])]

    rng = np.random.default_rng(SEED)
    res, plain_rows, group_rows = {}, [], []
    md = ["# CV thường so với CV nhóm theo nội dung chuẩn hóa", "",
          "| Trường | n | Số nhóm | Kiểu CV | Tỉ lệ val trùng train | κ (95% CI) | Macro-F1 (95% CI) |",
          "|---|---:|---:|---|---:|---|---|"]
    f2 = lambda x: f"{x:.3f}".replace(".", ",")
    for f in FIELDS:
        d = df[df[f].notna() & (df[f].astype(str).str.strip() != "") & df[tc].notna()].copy()
        d[f] = d[f].astype(str).str.strip()
        d = d.reset_index(drop=True)
        texts, y = d[tc].astype(str), d[f].values
        groups = pd.factorize(texts.map(norm_text))[0]
        classes = sorted(set(y)); K = len(classes); cid = {c: i for i, c in enumerate(classes)}
        yt = np.array([cid[v] for v in y])
        res[f] = {"n": len(d), "n_groups": int(groups.max() + 1)}
        for kind, splitter, g in (
            ("thường", StratifiedKFold(N_FOLDS, shuffle=True, random_state=SEED), None),
            ("nhóm", StratifiedGroupKFold(N_FOLDS, shuffle=True, random_state=SEED), groups)):
            pred, dup = oof(texts, y, splitter, g)
            yp = np.array([cid[v] for v in pred])
            k, m = metrics(yt, yp, K)
            lo, hi = boot(yt, yp, K, a.n_boot, rng)
            res[f][kind] = dict(kappa=k, kappa_ci95=[lo[0], hi[0]], macro_f1=m,
                                macro_f1_ci95=[lo[1], hi[1]], val_dup_rate=dup)
            md.append(f"| {f} | {len(d)} | {groups.max()+1} | {kind} | {dup*100:.1f}% | "
                      f"{f2(k)} ({f2(lo[0])}–{f2(hi[0])}) | {f2(m)} ({f2(lo[1])}–{f2(hi[1])}) |")
            rows = pd.DataFrame({"id": d[ic].values, "field": f, "gold": y, "pred": pred})
            (plain_rows if kind == "thường" else group_rows).append(rows)

    out.mkdir(parents=True)
    pd.concat(plain_rows).to_csv(out / "oof_plain.csv", index=False, encoding="utf-8-sig")
    pd.concat(group_rows).to_csv(out / "oof_grouped.csv", index=False, encoding="utf-8-sig")
    (out / "cv_grouped.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    md += ["", "CI: bootstrap trên dự đoán OOF gộp; không tính biến thiên do huấn luyện lại."]
    (out / "cv_grouped.md").write_text("\n".join(md), encoding="utf-8")
    console_encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    console_report = "\n".join(md) + f"\n\nĐã ghi vào {out}/"
    console_report = console_report.encode(
        console_encoding, errors="backslashreplace").decode(console_encoding)
    print(console_report)


if __name__ == "__main__":
    main()
