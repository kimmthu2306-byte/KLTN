#!/usr/bin/env python3
"""Bootstrap ghép cặp: so sánh nhiều hệ gán nhãn trên CÙNG tập mục.

Mỗi lần bootstrap dùng chung một bộ chỉ số mẫu cho mọi hệ, nên CI của HIỆU
(hệ tham chiếu − hệ khác) phản ánh đúng so sánh ghép cặp. Chỉ dùng các ID có
nhãn tay hợp lệ VÀ có dự đoán từ mọi hệ.
Các hàng gold có review_status=needs_review (hoặc cờ needs_review bật) bị loại.

Đầu vào dự đoán (mỗi hệ một file, khai báo dạng ten=duong_dan):
  - CSV dạng dài: cột id, field, pred (như oof_grouped.csv của 10_grouped_cv.py)
  - CSV dạng rộng: cột id + các cột sender_type, content_type, nhac_dia_danh
  - JSONL: mỗi dòng một object có id và nhãn ở cấp cao nhất hoặc trong
    labels/prediction/pred/output (KIỂM TRA lại với file JSONL v2/v3 thật).

Ví dụ:
  python 11_paired_bootstrap.py --gold hand_eval_v2.csv \
     --pred tfidf=cv_grouped_v1/oof_grouped.csv v3=preds_v3.jsonl v2=preds_v2.jsonl \
     --out paired_v1
Hệ đầu tiên trong --pred là hệ tham chiếu. Từ chối ghi đè.
"""
import argparse, json, sys
from pathlib import Path
import numpy as np
import pandas as pd

FIELDS = ["sender_type", "content_type", "nhac_dia_danh"]
SEED = 42
ID_CANDIDATES = ["content_id", "id", "ID", "Id", "row_id"]
NEST = ["labels", "prediction", "pred", "output", "result"]


def metrics(yt, yp, K):
    cm = np.bincount(yt * K + yp, minlength=K * K).reshape(K, K).astype(float)
    n = cm.sum()
    row, col, tp = cm.sum(1), cm.sum(0), np.diag(cm)
    po, pe = tp.sum() / n, (row * col).sum() / n ** 2
    kappa = (po - pe) / (1 - pe) if pe < 1 else np.nan
    den = row + col
    present = den > 0
    f1 = np.where(present, 2 * tp / np.where(den == 0, 1, den), 0)
    return kappa, f1[present].mean()


def load_pred(path):
    p = Path(path)
    out = {f: {} for f in FIELDS}
    if p.suffix.lower() == ".jsonl":
        for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            o = json.loads(line)
            i = next((o[k] for k in ID_CANDIDATES if k in o), None)
            if i is None:
                sys.exit(f"{p}: dòng {ln} không có id.")
            for f in FIELDS:
                v = o.get(f)
                if v is None:
                    for n in NEST:
                        if isinstance(o.get(n), dict) and f in o[n]:
                            v = o[n][f]; break
                if v is not None and str(v).strip() != "":
                    out[f][str(i)] = str(v).strip()
    else:
        d = pd.read_csv(p)
        ic = next((c for c in ID_CANDIDATES if c in d.columns), None)
        if ic is None:
            sys.exit(f"{p}: không có cột id.")
        if {"field", "pred"} <= set(d.columns):
            for i, f, v in zip(d[ic], d["field"], d["pred"]):
                if f in out and pd.notna(v):
                    out[f][str(i)] = str(v).strip()
        else:
            for f in FIELDS:
                if f in d.columns:
                    for i, v in zip(d[ic], d[f]):
                        if pd.notna(v) and str(v).strip():
                            out[f][str(i)] = str(v).strip()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--id-col", default=None)
    ap.add_argument("--pred", nargs="+", required=True, help="ten=duong_dan, hệ đầu là tham chiếu")
    ap.add_argument("--out", required=True)
    ap.add_argument("--n-boot", type=int, default=10_000)
    a = ap.parse_args()

    out = Path(a.out)
    if out.exists():
        sys.exit(f"'{out}' đã tồn tại; từ chối ghi đè.")
    systems = {}
    for item in a.pred:
        if "=" not in item:
            sys.exit(f"--pred phải có dạng ten=duong_dan, nhận '{item}'.")
        name, path = item.split("=", 1)
        systems[name] = load_pred(path)
    names = list(systems); ref = names[0]

    g = pd.read_csv(a.gold)
    ic = a.id_col or next((c for c in ID_CANDIDATES if c in g.columns), None)
    if ic is None:
        sys.exit("Gold không có cột id; dùng --id-col.")
    if "review_status" in g.columns:
        status = g["review_status"].astype(str).str.strip().str.lower()
        g = g[status.ne("needs_review")]
    if "needs_review" in g.columns:
        flag = g["needs_review"].astype(str).str.strip().str.lower()
        g = g[~flag.isin(["1", "true", "yes", "y", "x"])]

    rng = np.random.default_rng(SEED)
    f3 = lambda x: f"{x:.3f}".replace(".", ",")
    res, md = {}, ["# So sánh ghép cặp (bootstrap chung chỉ số mẫu)", "",
                   f"Hệ tham chiếu: **{ref}**. Hiệu = {ref} − hệ khác.", ""]
    for f in FIELDS:
        gg = g[g[f].notna() & (g[f].astype(str).str.strip() != "")]
        gold = {str(i): str(v).strip() for i, v in zip(gg[ic], gg[f])}
        ids = [i for i in gold if all(i in systems[s][f] for s in names)]
        if len(ids) < 10:
            md += [f"## `{f}`: chỉ {len(ids)} mục chung, bỏ qua.", ""]; continue
        classes = sorted(set(gold[i] for i in ids) | {systems[s][f][i] for s in names for i in ids})
        K, cid = len(classes), {c: k for k, c in enumerate(classes)}
        yt = np.array([cid[gold[i]] for i in ids])
        yp = {s: np.array([cid[systems[s][f][i]] for i in ids]) for s in names}
        n = len(ids)
        point = {s: metrics(yt, yp[s], K) for s in names}
        B = np.empty((a.n_boot, len(names), 2))
        for b in range(a.n_boot):
            idx = rng.integers(0, n, n)
            for j, s in enumerate(names):
                B[b, j] = metrics(yt[idx], yp[s][idx], K)
        ci = lambda x: np.nanpercentile(x, [2.5, 97.5])
        res[f] = {"n": n, "systems": {}, "diff_vs_ref": {}}
        md += [f"## `{f}` (n = {n} mục chung)", "",
               "| Hệ | κ (95% CI) | Macro-F1 (95% CI) |", "|---|---|---|"]
        for j, s in enumerate(names):
            kc, mc = ci(B[:, j, 0]), ci(B[:, j, 1])
            res[f]["systems"][s] = dict(kappa=point[s][0], kappa_ci95=kc.tolist(),
                                        macro_f1=point[s][1], macro_f1_ci95=mc.tolist())
            md.append(f"| {s} | {f3(point[s][0])} ({f3(kc[0])}–{f3(kc[1])}) | "
                      f"{f3(point[s][1])} ({f3(mc[0])}–{f3(mc[1])}) |")
        md += ["", f"| Hiệu ({ref} − …) | Δκ (95% CI) | ΔMacro-F1 (95% CI) | CI Δκ chứa 0? |", "|---|---|---|---|"]
        for j, s in enumerate(names[1:], 1):
            dk, dm = B[:, 0, 0] - B[:, j, 0], B[:, 0, 1] - B[:, j, 1]
            kc, mc = ci(dk), ci(dm)
            pk, pm = point[ref][0] - point[s][0], point[ref][1] - point[s][1]
            res[f]["diff_vs_ref"][s] = dict(delta_kappa=pk, delta_kappa_ci95=kc.tolist(),
                                            delta_macro_f1=pm, delta_macro_f1_ci95=mc.tolist())
            md.append(f"| {ref} − {s} | {f3(pk)} ({f3(kc[0])}–{f3(kc[1])}) | "
                      f"{f3(pm)} ({f3(mc[0])}–{f3(mc[1])}) | {'có' if kc[0] <= 0 <= kc[1] else 'không'} |")
        md.append("")
    md += ["Ghi chú: Macro-F1 tính trên các lớp xuất hiện trong nhãn tay hoặc dự đoán của mẫu. "
           "CI không tính biến thiên do huấn luyện lại; OOF của TF-IDF khác với việc chạy mô hình ngoài tập."]
    out.mkdir(parents=True)
    (out / "paired_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "paired_result.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md)); print(f"\nĐã ghi vào {out}/")


if __name__ == "__main__":
    main()
