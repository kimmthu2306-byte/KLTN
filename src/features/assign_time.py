"""
Bước features: gán thời điểm cho từng giao dịch VCB 13/09 + 14/09.

Quy tắc:
  1. Giờ trực tiếp: mẫu F1 (xxxxxx.ddmmyy.HHMMSS) hoặc F2 (đuôi .HHMMSS, ngày suy từ F1).
  2. Dòng có giờ nhưng lệch > 300 giây so với trung vị 51 dòng có giờ lân cận
     bị coi là NGOẠI LỆ: không dùng giờ đó (giữ lại trong cột t_exact để truy vết).
  3. Dòng ngoại lệ và dòng không có giờ (MBVCB, ...) được gán giờ theo vị trí dòng
     (nội suy giữa các dòng có giờ đáng tin).

Chạy từ thư mục gốc KLTN:
    python src/features/assign_time.py
Ra: data/processed/vcb_timed.csv  (KHÔNG chứa nội dung chuyển khoản, an toàn để chia sẻ hơn)
"""
import csv
import glob
import re
import sys
import atexit
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class Utf8Tee:
    def __init__(self, console, path):
        self.console = console
        self.file = open(path, "w", encoding="utf-8", newline="")
        atexit.register(self.file.close)

    def write(self, text):
        self.console.write(text)
        self.file.write(text)
        return len(text)

    def flush(self):
        self.console.flush()
        if not self.file.closed:
            self.file.flush()


if "--log" in sys.argv:
    log_index = sys.argv.index("--log")
    if log_index + 1 >= len(sys.argv):
        sys.exit("Thiếu đường dẫn sau --log")
    log_path = Path(sys.argv[log_index + 1])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    sys.stdout = Utf8Tee(sys.stdout, log_path)

EXT = Path("data/interim/extracted")
OUT = Path("data/processed/vcb_timed.csv")
ACC = "Vietcombank-0011001932418"
DAYS = ("20240913", "20240914")
BASE = datetime(2024, 9, 12)
WIN = 51            # cửa sổ trung vị trượt
OUT_THR = 300       # ngưỡng ngoại lệ (giây)
H12 = 43200

F1 = re.compile(r"(?<!\d)\d{6}\.(\d{2})(\d{2})(\d{2})\.(\d{2})(\d{2})(\d{2})(?!\d)")
F2 = re.compile(r"(?<!\d)\d{5,6}\.(\d{2})(\d{2})(\d{2})(?!\d)")


def pct(a, qs=(50, 95, 99)):
    a = np.asarray(a, dtype=float)
    if a.size == 0:
        return "không có"
    return f"n={a.size:,} " + " ".join(f"p{q}={np.percentile(a, q):.0f}" for q in qs) + f" max={a.max():.0f}"


def rmed(x):
    return pd.Series(x).rolling(WIN, center=True, min_periods=1).median().values


# ------------------------------------------------------------------ nạp
texts, meta = [], []
for day in DAYS:
    files = sorted(glob.glob(str(EXT / f"{ACC}-{day}-{day}_parsed_*.csv")))
    if not files:
        sys.exit(f"Không thấy CSV ngày {day} trong {EXT}")
    for f in files:
        with open(f, encoding="utf-8-sig", newline="") as h:
            for r in csv.DictReader(h):
                texts.append(r["TransactionDetails"])
                digits = re.sub(r"\D", "", r.get("CreditAmount", "") or "")
                meta.append((day, r.get("STT", ""), r.get("PageId", ""), r.get("Date", ""),
                             int(digits) if digits else None))
n = len(texts)
day_of = np.array([m[0] for m in meta])
print(f"Số dòng nạp: {n:,}")

# ---------------------------------------------------------- trích giờ
abs_t = np.full(n, np.nan)       # giây kể từ 12/09/2024 00:00
kind = np.array(["none"] * n, dtype=object)
sod = np.full(n, -1)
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
for i in range(n):
    if kind[i] in ("F1", "F2"):
        chan[i] = kind[i]

# ------------------------------- lượt 1: suy ngày cho F2 từ F1 lân cận
idx1 = np.where(kind == "F1")[0]
ref_all = np.interp(np.arange(n), idx1, rmed(abs_t[idx1]))
idx2 = np.where(kind == "F2")[0]
ref2 = ref_all[idx2]
bd = np.floor(ref2 / 86400) * 86400
cands = bd[:, None] + sod[idx2][:, None] + np.array([-86400, 0, 86400])[None, :]
abs_t[idx2] = cands[np.arange(len(idx2)), np.abs(cands - ref2[:, None]).argmin(axis=1)]

# ---------------------------------------------------- phát hiện ngoại lệ
kn = np.where(~np.isnan(abs_t))[0]
dev = np.full(n, np.nan)
dev[kn] = abs_t[kn] - rmed(abs_t[kn])
flag_out = np.zeros(n, bool)
flag_out[kn] = np.abs(dev[kn]) > OUT_THR

# --------------------------------- lượt 2: nội suy từ các dòng đáng tin
trusted = np.where(~np.isnan(abs_t) & ~flag_out)[0]
curve = np.interp(np.arange(n), trusted, rmed(abs_t[trusted]))
t_est = np.where(np.isin(np.arange(n), trusted), abs_t, curve)

pos = np.searchsorted(trusted, np.arange(n))
left = trusted[np.clip(pos - 1, 0, len(trusted) - 1)]
right = trusted[np.clip(pos, 0, len(trusted) - 1)]
gap = np.minimum(np.abs(np.arange(n) - left), np.abs(right - np.arange(n)))
gap[trusted] = 0

source = np.where(np.isin(np.arange(n), trusted), kind, "interp")
flag = np.array([""] * n, dtype=object)
for i in np.where(flag_out)[0]:
    flag[i] = "outlier_12h" if abs(abs(dev[i]) - H12) < 600 else "outlier"


def ts(a):
    s = pd.Timestamp(BASE) + pd.to_timedelta(a, unit="s")
    return pd.Series(s).dt.strftime("%Y-%m-%d %H:%M:%S").where(~np.isnan(a), "")


stt = [m[1] for m in meta]
df = pd.DataFrame({
    "row_id": [f"{m[0]}-{m[1]}" for m in meta],
    "day": day_of, "STT": stt, "PageId": [m[2] for m in meta],
    "Date": [m[3] for m in meta],
    "amount": pd.array([m[4] for m in meta], dtype="Int64"),
    "channel": chan, "time_source": source, "flag": flag,
    "t_exact": ts(abs_t), "t_est": ts(t_est), "gap_rows": gap,
})
OUT.parent.mkdir(parents=True, exist_ok=True)
df.to_csv(OUT, index=False, encoding="utf-8")
print(f"Đã ghi {OUT} ({len(df):,} dòng, đủ số dòng đầu vào, không loại dòng nào)")

# ============================================================ chẩn đoán
print("\n=== A) NGUỒN GIỜ SAU XỬ LÝ ===")
for k, v in Counter(source).most_common():
    print(f"  {k:8s}{v:>10,}  {v / n:6.1%}")
print(f"  trong đó ngoại lệ bị thay bằng nội suy: {int(flag_out.sum()):,}")

print("\n=== B) CÁCH XA DÒNG ĐÁNG TIN GẦN NHẤT (số dòng), chỉ dòng nội suy ===")
it = source == "interp"
for ch in ("MBVCB", "P02009704", "khac", "F1", "F2"):
    sel = it & (chan == ch)
    if sel.any():
        print(f"  {ch:10s}", pct(gap[sel], (50, 95, 99)))

print("\n=== C) NGOẠI LỆ GIỜ (|lệch| > 300s) ===")
fo = np.where(flag_out)[0]
d = dev[fo]
is12 = np.abs(np.abs(d) - H12) < 600
mid = (~is12) & (np.abs(d) <= 3600)
big = (~is12) & (np.abs(d) > 3600)
print(f"  lệch 300-3600s: {int(mid.sum()):,} | lệch ~12 giờ: {int(is12.sum()):,} | lệch khác > 1 giờ: {int(big.sum()):,}")
print("  theo kênh:", {str(k): v for k, v in Counter(chan[fo]).items()})
if is12.any():
    print("  nhóm ~12 giờ, dấu của lệch:", {int(k): v for k, v in Counter(np.sign(d[is12]).astype(int)).items()})
for name, mask_ in (("~12 giờ", is12), ("khác > 1 giờ", big)):
    if mask_.any():
        pairs = Counter()
        for i in fo[mask_]:
            emb = int((abs_t[i] % 86400) // 3600)
            nb = int(((abs_t[i] - dev[i]) % 86400) // 3600)
            pairs[(emb, nb)] += 1
        print(f"  cặp (giờ trong mã -> giờ lân cận) nhóm {name}, top 10:", pairs.most_common(10))
if mid.any():
    r10 = Counter((np.round(d[mid] / 10) * 10).astype(int))
    print("  nhóm 300-3600s, giá trị lệch hay gặp (làm tròn 10s):", r10.most_common(6))
dec = Counter()
for i in fo:
    first = int(np.where(day_of == day_of[i])[0][0])
    size = int((day_of == day_of[i]).sum())
    dec[(str(day_of[i]), min(9, int(10 * (i - first) / size)))] += 1
print("  phân bố theo decile vị trí trong file (ngày, decile):", sorted(dec.items()))