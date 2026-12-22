import pandas as pd

d = pd.read_csv("data/processed/vcb_timed.csv", dtype=str, keep_default_na=False)
f = d[d.flag == "outlier_12h"].copy()

for day, g in f.groupby("day"):
    lo, hi = g.t_est.min(), g.t_est.max()
    ok = d[(d.day == day) & (d.time_source == "F1") & (d.t_est >= lo) & (d.t_est <= hi)]
    print(day, "khoảng", lo, "->", hi, "| dòng lỗi", len(g), "| dòng F1 bình thường cùng khoảng", len(ok))

ex = pd.to_datetime(f.t_exact) + pd.Timedelta(hours=12)
err = (ex - pd.to_datetime(f.t_est)).dt.total_seconds().abs()
print("sai số nội suy so với giờ gốc + 12h (giây):",
      err.describe(percentiles=[.5, .95, .99]).round(1).to_dict())