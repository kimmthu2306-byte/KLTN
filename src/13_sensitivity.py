#!/usr/bin/env python3
"""Phân tích độ nhạy: kết quả chính có đổi không khi loại dòng đáng ngờ?

Kịch bản (mỗi kịch bản bỏ một nhóm dòng khỏi vcb_timed.csv, rồi so với toàn bộ):
  base        toàn bộ dữ liệu
  no_zero     bỏ dòng số tiền 0 (cờ is_zero_amount hoặc amount == 0)
  no_outlier  bỏ dòng có giờ ngoại lệ (cần cột --outlier-col; bỏ qua nếu thiếu)
  no_edge     bỏ dòng edge_flag (200 dòng đầu/cuối mỗi ngày)
  embedded    chỉ giữ dòng có giờ nhúng (time_source in F1/F2; "chuỗi phụ")
  no_all      bỏ đồng thời zero + outlier + edge

Thước đo mặc định (thang ô 5 phút): số giao dịch và tổng số tiền theo ô, so với base
bằng Spearman, Pearson, sai khác tương đối lớn nhất (ô có >= --min-count giao dịch),
ô đỉnh có đổi không, số ô trong top-10 giữ nguyên.
=> Thêm thước đo chính thật của Bài A vào hàm primary_metrics().

Ví dụ:
  python 12_sensitivity.py --input vcb_timed.csv --out sensitivity_v1 \
      --time-col t_exact --amount-col amount --outlier-col time_outlier
Từ chối ghi đè thư mục kết quả.
"""
import argparse, json, sys
from pathlib import Path
import numpy as np
import pandas as pd


def primary_metrics(d: pd.DataFrame, time_col: str, amount_col: str, bin_min: int):
    """Trả về (series số giao dịch theo ô, series số tiền theo ô).
    Thay hoặc mở rộng hàm này bằng thước đo chính của Bài A."""
    b = pd.to_datetime(d[time_col]).dt.floor(f"{bin_min}min")
    cnt = d.groupby(b).size()
    amt = d.groupby(b)[amount_col].sum() if amount_col in d.columns else None
    return cnt, amt


def compare(base, other, min_count):
    idx = base.index
    o = other.reindex(idx, fill_value=0).astype(float)
    b = base.astype(float)
    res = {}
    res["spearman"] = float(b.corr(o, method="spearman"))
    res["pearson"] = float(b.corr(o))
    mask = b >= min_count
    rel = ((o[mask] - b[mask]).abs() / b[mask]) if mask.any() else pd.Series(dtype=float)
    res["max_rel_diff"] = float(rel.max()) if len(rel) else float("nan")
    res["median_rel_diff"] = float(rel.median()) if len(rel) else float("nan")
    res["peak_bin_base"] = str(b.idxmax())
    res["peak_bin_scenario"] = str(o.idxmax()) if o.sum() > 0 else ""
    res["peak_same"] = bool(res["peak_bin_base"] == res["peak_bin_scenario"])
    tb, to = set(b.nlargest(10).index), set(o.nlargest(10).index)
    res["top10_overlap"] = len(tb & to)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--time-col", default="t_exact")
    ap.add_argument("--amount-col", default="amount")
    ap.add_argument("--zero-col", default="is_zero_amount")
    ap.add_argument("--edge-col", default="edge_flag")
    ap.add_argument("--outlier-col", default=None, help="cột cờ giờ ngoại lệ (1/True)")
    ap.add_argument("--source-col", default="time_source")
    ap.add_argument("--embedded-values", default="F1,F2")
    ap.add_argument("--bin-min", type=int, default=5)
    ap.add_argument("--min-count", type=int, default=50)
    a = ap.parse_args()

    out = Path(a.out)
    if out.exists():
        sys.exit(f"'{out}' đã tồn tại; từ chối ghi đè.")
    d = pd.read_csv(a.input)
    if a.time_col not in d.columns:
        sys.exit(f"Thiếu cột giờ '{a.time_col}'. Cột hiện có: {list(d.columns)}")

    truthy = lambda s: s.astype(str).str.strip().str.lower().isin(["1", "true", "t", "yes"])
    flags, notes = {}, []
    if a.zero_col in d.columns:
        flags["zero"] = truthy(d[a.zero_col])
    elif a.amount_col in d.columns:
        flags["zero"] = d[a.amount_col] == 0
    else:
        notes.append("Không có cờ 0 VND nên bỏ kịch bản no_zero.")
    if a.edge_col in d.columns:
        flags["edge"] = truthy(d[a.edge_col])
    else:
        notes.append(f"Không có cột '{a.edge_col}' nên bỏ kịch bản no_edge.")
    if a.outlier_col and a.outlier_col in d.columns:
        flags["outlier"] = truthy(d[a.outlier_col])
    else:
        notes.append("Không có cột giờ ngoại lệ (--outlier-col) nên bỏ kịch bản no_outlier.")

    scen = {"base": pd.Series(True, index=d.index)}
    if "zero" in flags: scen["no_zero"] = ~flags["zero"]
    if "outlier" in flags: scen["no_outlier"] = ~flags["outlier"]
    if "edge" in flags: scen["no_edge"] = ~flags["edge"]
    if a.source_col in d.columns:
        vals = [v.strip() for v in a.embedded_values.split(",")]
        scen["embedded"] = d[a.source_col].astype(str).isin(vals)
    else:
        notes.append(f"Không có cột '{a.source_col}' nên bỏ kịch bản embedded.")
    if len(flags) > 1:
        bad = pd.Series(False, index=d.index)
        for f in flags.values(): bad |= f
        scen["no_all"] = ~bad

    cnt_b, amt_b = primary_metrics(d, a.time_col, a.amount_col, a.bin_min)
    tot_amt = d[a.amount_col].sum() if a.amount_col in d.columns else None
    rows, res = [], {}
    for name, keep in scen.items():
        s = d[keep]
        cnt, amt = primary_metrics(s, a.time_col, a.amount_col, a.bin_min)
        r = {"scenario": name, "n_rows": int(len(s)), "rows_removed": int(len(d) - len(s)),
             "pct_rows_removed": 100 * (len(d) - len(s)) / len(d)}
        if tot_amt:
            r["pct_amount_removed"] = 100 * (tot_amt - s[a.amount_col].sum()) / tot_amt
        r.update({f"count_{k}": v for k, v in compare(cnt_b, cnt, a.min_count).items()})
        if amt_b is not None and amt is not None:
            r.update({f"amount_{k}": v for k, v in compare(amt_b, amt, 1).items()
                      if k in ("spearman", "pearson")})
        rows.append(r); res[name] = r

    out.mkdir(parents=True)
    pd.DataFrame(rows).to_csv(out / "sensitivity.csv", index=False, encoding="utf-8-sig")
    (out / "sensitivity.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    f = lambda x: f"{x:.4f}".replace(".", ",")
    md = ["# Phân tích độ nhạy (ô %d phút)" % a.bin_min, "",
          "| Kịch bản | Số dòng | Dòng bị loại (%) | Spearman (số giao dịch) | Sai khác tương đối lớn nhất | Ô đỉnh đổi? | Top-10 giữ nguyên |",
          "|---|---:|---:|---:|---:|---|---:|"]
    for r in rows:
        md.append(f"| {r['scenario']} | {r['n_rows']:,} | {r['pct_rows_removed']:.2f} | "
                  f"{f(r['count_spearman'])} | {f(r['count_max_rel_diff'])} | "
                  f"{'không' if r['count_peak_same'] else 'có'} | {r['count_top10_overlap']}/10 |".replace(",", "."))
    md += [""] + [f"- {n}" for n in notes]
    (out / "sensitivity.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md)); print(f"\nĐã ghi vào {out}/")


if __name__ == "__main__":
    main()
