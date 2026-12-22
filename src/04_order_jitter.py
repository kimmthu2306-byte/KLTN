"""Đo độ lệch thứ tự dòng so với giờ nhúng, và độ lệch của giờ nội suy so với các dòng có giờ thật lân cận.
Chỉ cần vcb_timed.csv.   python 04_order_jitter.py data/processed/vcb_timed.csv"""
import sys
import numpy as np
import pandas as pd
from common import load_timed

WIN = 201          # cửa sổ trung vị trượt (số dòng có giờ thật)
OUTLIER = 3600     # |lệch| > 1 giờ coi là ngoại lệ (giờ lệch ~12h) và bỏ khỏi thống kê
Q = [0.5, 0.9, 0.95, 0.99]

def to_s(ts):
    """Số giây kể từ epoch, đúng với mọi độ phân giải datetime64 (s/ms/us/ns) của pandas."""
    return (ts - pd.Timestamp("1970-01-01")).dt.total_seconds()


df = load_timed(sys.argv[1]).sort_values(["day", "STT"]).reset_index(drop=True)
df["t_est_s"] = to_s(df["t_est"])
for day, g in df.groupby("day"):
    g = g.reset_index(drop=True)
    print(f"\n=== day {day} ===")
    a = g[g["t_exact"].notna()][["STT", "t_exact"]].copy()
    a["s"] = to_s(a["t_exact"])
    a["loc"] = a["s"].rolling(WIN, center=True, min_periods=WIN // 4).median()
    a["dev"] = a["s"] - a["loc"]
    big = a["dev"].abs() > OUTLIER
    print(f"Dòng có giờ thật: {len(a):,}; ngoại lệ |lệch|>1h: {big.sum():,}")
    dev = a.loc[~big, "dev"].dropna()
    print("Lệch của giờ thật so với trung vị lân cận (giây), |lệch| theo phân vị:",
          {f"p{int(q*100)}": int(dev.abs().quantile(q)) for q in Q})
    rho = a.loc[~big, ["STT", "s"]].corr(method="spearman").iloc[0, 1]
    print(f"Spearman(STT, giờ thật) = {rho:.5f}")

    m = pd.merge_asof(g[["STT", "channel", "time_source", "t_est_s"]], a[["STT", "loc"]],
                      on="STT", direction="nearest").dropna(subset=["loc"])
    m["off"] = m["t_est_s"] - m["loc"]
    m = m[m["off"].abs() < OUTLIER]
    print("\nLệch của t_est so với trung vị giờ thật lân cận (giây), theo nguồn giờ:")
    print(m.groupby("time_source")["off"].describe(percentiles=[.1, .5, .9])[["count", "mean", "10%", "50%", "90%"]].round(1).to_string())
    it = m[m["time_source"] == "interp"].copy()
    it["decile_vi_tri"] = pd.qcut(it["STT"], 10, labels=False, duplicates="drop")
    print("\nLệch trung vị của dòng nội suy (giây) theo thập phân vị vị trí trong file:")
    print(it.groupby("decile_vi_tri")["off"].median().round(1).to_string())
    print("\nLệch trung vị của dòng nội suy theo kênh:")
    print(it.groupby("channel")["off"].agg(["count", "median"]).round(1).to_string())