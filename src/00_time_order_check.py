"""Kiểm tra t_est có đơn điệu theo STT không, và nội suy có nằm giữa hai mốc giờ thật không.
Chỉ cần vcb_timed.csv.   python 00_time_order_check.py data/processed/vcb_timed.csv"""
import sys
import pandas as pd
from common import load_timed

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

df = load_timed(sys.argv[1]).sort_values(["day", "STT"])
for day, g in df.groupby("day"):
    g = g.reset_index(drop=True)
    print(f"\n=== day {day}: {len(g):,} dòng ===")
    d = g["t_est"].diff().dt.total_seconds()
    print(f"t_est giảm so với dòng trước: {(d < 0).sum():,} cặp ({(d < 0).mean():.2%}), "
          f"lùi nhiều nhất {d.min():.0f}s")
    a = g[g["t_exact"].notna()]
    da = a["t_exact"].diff().dt.total_seconds()
    print(f"Chỉ xét dòng có giờ thật ({len(a):,}): giảm {(da < 0).sum():,} cặp ({(da < 0).mean():.2%}), "
          f"lùi nhiều nhất {da.min():.0f}s")
    prev_a = g["t_exact"].ffill()
    next_a = g["t_exact"].bfill()
    lo = pd.concat([prev_a, next_a], axis=1).min(axis=1)
    hi = pd.concat([prev_a, next_a], axis=1).max(axis=1)
    mono = prev_a <= next_a            # hai mốc kề nhau đúng thứ tự
    it = g[g["time_source"] == "interp"]
    out = (it["t_est"] < lo[it.index]) | (it["t_est"] > hi[it.index])
    print("Nội suy ngoài [min, max] của hai mốc:", int(out.sum()), "/", len(it))
    print("  trong đó hai mốc đơn điệu:", int((out & mono[it.index]).sum()),
          "| hai mốc đảo thứ tự:", int((out & ~mono[it.index]).sum()))
    print("Số cặp mốc kề nhau đảo thứ tự:",
          int((~mono & prev_a.notna() & next_a.notna()).sum()))
    bad = it[out]
    if len(bad):
        print(bad[["STT", "channel", "t_est", "gap_rows"]].assign(
            prev=prev_a[bad.index], nxt=next_a[bad.index]).head(10).to_string(index=False))
    big = d.nsmallest(5)
    print("5 bước lùi lớn nhất (STT, giây):", [(int(g.loc[i, 'STT']), int(v)) for i, v in big.items() if v < 0])
