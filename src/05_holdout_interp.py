"""Kiểm che-giờ: che một phần các dòng có giờ thật, dựng lại đường cong như assign_time.py
(np.interp trên trung vị trượt của các mốc còn lại), rồi so với giờ thật của dòng bị che.
Chỉ cần vcb_timed.csv.   python 05_holdout_interp.py data/processed/vcb_timed.csv [số_lần=5]

QUAN TRỌNG: hàm rmed() bên dưới phải GIỐNG hàm rmed trong assign_time.py (cửa sổ, centered, min_periods).
Nếu khác, copy hàm của bạn đè lên."""
import sys
import numpy as np
import pandas as pd
from common import load_timed

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

WIN = 51
REPS = int(sys.argv[2]) if len(sys.argv) > 2 else 5
BINS = [(1, 1), (2, 3), (4, 10), (11, 50), (51, 10**9)]
EDGE = 200


def rmed(x):
    return pd.Series(x).rolling(WIN, center=True, min_periods=1).median().to_numpy()


def to_s(ts):
    return (ts - pd.Timestamp("1970-01-01")).dt.total_seconds().to_numpy()


def wquant(v, w, q):
    o = np.argsort(v)
    v, w = v[o], w[o]
    c = np.cumsum(w) / w.sum()
    return v[np.searchsorted(c, q)]


def bin_of(gap):
    out = np.full(len(gap), -1)
    for k, (lo, hi) in enumerate(BINS):
        out[(gap >= lo) & (gap <= hi)] = k
    return out


def holdout(y, trusted, hold):
    n = len(y)
    keep = np.setdiff1d(trusted, hold)
    curve = np.interp(np.arange(n), keep, rmed(y[keep]))
    pos = np.searchsorted(keep, hold)
    left = keep[np.clip(pos - 1, 0, len(keep) - 1)]
    right = keep[np.clip(pos, 0, len(keep) - 1)]
    gap = np.minimum(np.abs(hold - left), np.abs(right - hold))
    return curve[hold] - y[hold], gap


df = load_timed(sys.argv[1]).sort_values(["day", "STT"])
rng = np.random.default_rng(42)
print(f"Holdout interpolation: window={WIN}, repetitions={REPS}, seed=42")
for day, g in df.groupby("day"):
    g = g.reset_index(drop=True)
    n = len(g)
    y = to_s(g["t_exact"])
    trusted = np.where(g["time_source"].isin(["F1", "F2"]) & ~np.isnan(y))[0]
    real = g.loc[g["time_source"] == "interp", "gap_rows"].to_numpy()
    real_share = np.array([((real >= lo) & (real <= hi)).mean() for lo, hi in BINS])
    print(f"\n=== day {day}: {n:,} dòng, {len(trusted):,} mốc tin cậy, {len(real):,} dòng nội suy thật ===")
    print("Phân bố khoảng cách tới mốc gần nhất của dòng nội suy thật (gap_rows):",
          {f"{lo}-{hi if hi < 10**9 else '+'}": f"{s:.1%}" for (lo, hi), s in zip(BINS, real_share)})

    for mode in ("ngẫu nhiên 20%", "ngẫu nhiên 50%", "khối 30 mốc liên tiếp (~20%)"):
        errs, gaps, idxs = [], [], []
        for _ in range(REPS):
            if mode.startswith("ngẫu nhiên"):
                frac = 0.2 if "20" in mode else 0.5
                hold = np.sort(rng.choice(trusted, int(frac * len(trusted)), replace=False))
            else:
                starts = rng.choice(len(trusted) - 30, size=int(0.2 * len(trusted) / 30), replace=False)
                hold = np.unique(np.concatenate([trusted[s:s + 30] for s in starts]))
            e, gp = holdout(y, trusted, hold)
            errs.append(e); gaps.append(gp); idxs.append(hold)
        e, gp, ix = map(np.concatenate, (errs, gaps, idxs))
        b = bin_of(gp)
        print(f"\n-- Che {mode}, {REPS} lần, {len(e):,} dòng bị che --")
        print(f"   |sai số| toàn bộ (giây): p50={np.quantile(np.abs(e), .5):.0f}  p90={np.quantile(np.abs(e), .9):.0f}  "
              f"p99={np.quantile(np.abs(e), .99):.0f}; lệch trung bình có dấu {e.mean():.1f}")
        rows = []
        for k, (lo, hi) in enumerate(BINS):
            m = b == k
            if m.sum() >= 30:
                a = np.abs(e[m])
                rows.append((f"{lo}-{hi if hi < 10**9 else '+'}", int(m.sum()), np.median(a),
                             np.quantile(a, .9), np.quantile(a, .99)))
        print(pd.DataFrame(rows, columns=["gap", "n", "p50", "p90", "p99"]).round(0).to_string(index=False))
        ok = np.array([(b == k).sum() >= 30 for k in range(len(BINS))])
        if ok.any():
            w = np.array([real_share[k] / max((b == k).sum(), 1) if ok[k] else 0 for k in range(len(BINS))])[np.clip(b, 0, None)]
            w = np.where(b >= 0, w, 0)
            a = np.abs(e)
            print(f"   Ước lượng cho phân bố gap thật (trọng số): p50={wquant(a, w, .5):.0f}  "
                  f"p90={wquant(a, w, .9):.0f}  p99={wquant(a, w, .99):.0f} giây")
        edge = (ix < EDGE) | (ix >= n - EDGE)
        if edge.sum() >= 30:
            print(f"   Dòng ở mép file ({EDGE} dòng đầu/cuối, n={int(edge.sum())}): "
                  f"p50={np.median(np.abs(e[edge])):.0f}  p90={np.quantile(np.abs(e[edge]), .9):.0f}  "
                  f"p99={np.quantile(np.abs(e[edge]), .99):.0f} giây; còn lại giữa file: "
                  f"p99={np.quantile(np.abs(e[~edge]), .99):.0f} giây")
