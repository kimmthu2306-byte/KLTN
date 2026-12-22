"""
Đo độ phủ và độ tin cậy của giờ nhúng trong nội dung VCB 13/09 + 14/09.

Định dạng 1 (F1): xxxxxx.ddmmyy.HHMMSS         -> có đủ ngày + giờ
Định dạng 2 (F2): ...<5-6 số>.HHMMSS (đuôi)     -> chỉ có giờ, ngày suy từ F1 lân cận

Chạy từ thư mục gốc KLTN:
    python src/dev/check_time.py
Không in tên người: mẫu nội dung được che (chữ -> a, số -> 9).
"""
import csv
import glob
import re
import sys
from datetime import datetime

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXT = "data/interim/extracted"
ACC = "Vietcombank-0011001932418"
DAYS = ("20240913", "20240914")
BASE = datetime(2024, 9, 12)
SEED = 42
WIN = 51          # cửa sổ trung vị trượt (số mã làm mượt)

F1 = re.compile(r"(?<!\d)\d{6}\.(\d{2})(\d{2})(\d{2})\.(\d{2})(\d{2})(\d{2})(?!\d)")
F2 = re.compile(r"(?<!\d)\d{5,6}\.(\d{2})(\d{2})(\d{2})(?!\d)")


def mask(s, n=70):
    s = re.sub(r"[^\W\d_]", "a", s.replace("\n", " "))
    return re.sub(r"\d", "9", s)[:n]


def pct(a, qs=(50, 95, 99)):
    a = np.asarray(a, dtype=float)
    if a.size == 0:
        return "không có"
    out = [f"p{q}={np.percentile(a, q):.0f}" for q in qs]
    return f"n={a.size:,} " + " ".join(out) + f" max={a.max():.0f}"


# ------------------------------------------------------------------ nạp
texts, day_of = [], []
for day in DAYS:
    files = sorted(glob.glob(f"{EXT}/{ACC}-{day}-{day}_parsed_*.csv"))
    if not files:
        sys.exit(f"Không thấy CSV ngày {day} trong {EXT}")
    for f in files:
        with open(f, encoding="utf-8-sig", newline="") as h:
            for r in csv.DictReader(h):
                texts.append(r["TransactionDetails"])
                day_of.append(day)
day_of = np.array(day_of)
n = len(texts)
print(f"Tổng số dòng nạp: {n:,}")

# ------------------------------------------------------------- phân loại
abs_t = np.full(n, np.nan)        # giây kể từ 12/09/2024 00:00
kind = np.array(["none"] * n, dtype=object)
sod = np.full(n, -1)              # giây trong ngày của F2
chan = np.array([""] * n, dtype=object)

for i, v in enumerate(texts):
    got = False
    for m in F1.finditer(v):
        dd, mo, yy, hh, mi, ss = map(int, m.groups())
        if hh < 24 and mi < 60 and ss < 60:
            try:
                abs_t[i] = (datetime(2000 + yy, mo, dd, hh, mi, ss) - BASE).total_seconds()
            except ValueError:
                continue
            kind[i] = "F1"
            got = True
            break
    if got:
        continue
    for m in F2.finditer(v):
        hh, mi, ss = map(int, m.groups())
        if hh < 24 and mi < 60 and ss < 60:
            sod[i] = hh * 3600 + mi * 60 + ss
            kind[i] = "F2"
            got = True
            break
    if not got:
        u = v.upper()
        chan[i] = ("MBVCB" if "MBVCB" in u
                   else "P02009704" if v.lstrip().startswith("02009704") else "khac")

# ---------------------------------------------- F2: suy ngày từ F1 lân cận
idx1 = np.where(kind == "F1")[0]
smooth1 = pd.Series(abs_t[idx1]).rolling(WIN, center=True, min_periods=1).median().values
ref_all = np.interp(np.arange(n), idx1, smooth1)

idx2 = np.where(kind == "F2")[0]
ref2 = ref_all[idx2]
base_day = np.floor(ref2 / 86400) * 86400
cands = base_day[:, None] + sod[idx2][:, None] + np.array([-86400, 0, 86400])[None, :]
pick = np.abs(cands - ref2[:, None]).argmin(axis=1)
abs_t[idx2] = cands[np.arange(len(idx2)), pick]
lag2 = abs_t[idx2] - ref2

# ----------------------------------------------------------- 1) độ phủ
print("\n=== 1) ĐỘ PHỦ GIỜ ===")
print(f"{'':10s}{'tổng':>10s}{'F1':>10s}{'F2':>10s}{'MBVCB':>10s}{'P02009704':>11s}{'khác':>10s}{'có giờ':>9s}")
for day in DAYS + ("tất cả",):
    mk = np.ones(n, bool) if day == "tất cả" else (day_of == day)
    c = lambda k: int((mk & (kind == k)).sum())
    cc = lambda ch: int((mk & (kind == "none") & (chan == ch)).sum())
    tot = int(mk.sum())
    has = c("F1") + c("F2")
    print(f"{day:10s}{tot:>10,}{c('F1'):>10,}{c('F2'):>10,}{cc('MBVCB'):>10,}"
          f"{cc('P02009704'):>11,}{cc('khac'):>10,}{has / tot:>9.1%}")

print("\nMẫu hình dạng dòng KHÔNG có giờ, kênh 'khác' (đã che chữ/số):")
for i in np.where((kind == "none") & (chan == "khac"))[0][:6]:
    print("  ", mask(texts[i]))

# ------------------------------------------- 2) F2 có cùng loại giờ với F1?
print("\n=== 2) F2 so với giờ F1 lân cận (mốc = trung vị trượt F1) ===")
print("chênh lệch tuyệt đối (giây):", pct(np.abs(lag2)))
print("chênh lệch có dấu, trung vị (giây):", f"{np.median(lag2):.0f}")
for thr in (60, 120, 300, 3600):
    print(f"  tỷ lệ |chênh| <= {thr:>4d}s: {(np.abs(lag2) <= thr).mean():.1%}")

# -------------------------------- 3) sai số nội suy theo thứ tự dòng (giữ lại 10%)
print("\n=== 3) SAI SỐ GÁN GIỜ THEO VỊ TRÍ DÒNG (giấu 10% dòng có giờ rồi đoán lại) ===")
known = np.where(~np.isnan(abs_t))[0]
rng = np.random.default_rng(SEED)
hold = rng.random(known.size) < 0.10
base_idx, test_idx = known[~hold], known[hold]
sm = pd.Series(abs_t[base_idx]).rolling(WIN, center=True, min_periods=1).median().values
est = np.interp(test_idx, base_idx, sm)
err = abs_t[test_idx] - est
for k in ("F1", "F2"):
    sel = kind[test_idx] == k
    print(f"{k}: |sai số| (giây):", pct(np.abs(err[sel])))
for thr in (60, 120, 300):
    print(f"  tỷ lệ |sai số| <= {thr:>3d}s (tất cả): {(np.abs(err) <= thr).mean():.1%}")
print("Lưu ý: kiểm tra này chỉ đại diện cho dòng CÓ giờ; dòng MBVCB có thể lệch khác.")

# ----------------------------------------- 5) dòng có giờ lệch xa lân cận
print("\n=== 5) DÒNG CÓ GIỜ LỆCH XA LÂN CẬN (nghi ngờ) ===")
kn = np.where(~np.isnan(abs_t))[0]
sm_all = pd.Series(abs_t[kn]).rolling(WIN, center=True, min_periods=1).median().values
dev = abs_t[kn] - sm_all
for thr in (300, 3600):
    sel = np.abs(dev) > thr
    print(f"|lệch| > {thr:>4d}s: {int(sel.sum()):,} dòng "
          f"(F1={int((sel & (kind[kn] == 'F1')).sum())}, F2={int((sel & (kind[kn] == 'F2')).sum())})")
bad = kn[np.abs(dev) > 300]
first = {d: int(np.where(day_of == d)[0][0]) for d in DAYS}
size = {d: int((day_of == d).sum()) for d in DAYS}
if bad.size:
    head = [i for i in bad if (i - first[day_of[i]]) < 0.02 * size[day_of[i]]]
    print(f"Trong số đó nằm ở 2% dòng đầu của file: {len(head):,}/{bad.size:,}")
    d_bad = dev[np.abs(dev) > 300]
    for i, dv in list(zip(bad, d_bad))[:15]:
        d = day_of[i]
        print(f"  {d} STT {i - first[d] + 1:>7d} | {kind[i]} | lệch {dv:>9.0f}s | {mask(texts[i], 60)}")

# ------------------------------------------------ 4) 19 dòng neg_or_zero
print("\n=== 4) CÁC DÒNG BỊ CỜ neg_or_zero (13/09) ===")
fp = f"{EXT}/{ACC}-20240913-20240913_flagged.csv"
try:
    with open(fp, encoding="utf-8-sig", newline="") as h:
        rows = [r for r in csv.DictReader(h) if "neg_or_zero" in r["flags"]]
    print(f"{len(rows)} dòng")
    for r in rows[:20]:
        print(f"  STT {r['STT']:>7s} | trang {r['PageId']:>6s} | CreditAmount={r['CreditAmount']!r} "
              f"| cờ={r['flags']} | {mask(r['TransactionDetails'], 50)}")
except FileNotFoundError:
    print("Không thấy file flagged:", fp)