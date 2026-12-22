import csv, glob, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

NEW = "data/interim/extracted"
OLD = "archive/vcb_v1"
ACC = "Vietcombank-0011001932418"
MAIN = re.compile(r"(?<!\d)(\d{6})\.(\d{6})\.(\d{6})(?!\d)")
OTHER = re.compile(r"(?<!\d)\d{5,6}\.(\d{6})(?!\d)")

def read(folder, day):
    rows = []
    for f in sorted(glob.glob(f"{folder}/{ACC}-{day}-{day}_parsed_*.csv")):
        with open(f, encoding="utf-8-sig", newline="") as h:
            rows += list(csv.DictReader(h))
    return rows

d13, d14 = read(NEW, "20240913"), read(NEW, "20240914")

# 1) bản mới so với bản cũ: mọi cột trừ STT phải giống hệt
COLS = ["PageId", "Date", "Time", "DocumentNumber", "ReferenceNumber",
        "TransactionDetails", "DebitAmount", "CreditAmount", "Balance", "OffsetAccount"]
for day, new in (("20240913", d13), ("20240914", d14)):
    old = read(OLD, day)
    if len(old) != len(new):
        print(day, "so dong lech", len(old), len(new)); continue
    diff = sum(any(a[c] != b[c] for c in COLS) for a, b in zip(old, new))
    print(day, "so dong khac noi dung so voi ban cu:", diff)

# 2) chồng lấn giữa cuối 13/09 và đầu 14/09
N = 5000
tail = {m.group(0): (r["CreditAmount"], r["STT"]) for r in d13[-N:]
        for m in MAIN.finditer(r["TransactionDetails"])}
head = {m.group(0): (r["CreditAmount"], r["STT"]) for r in d14[:N]
        for m in MAIN.finditer(r["TransactionDetails"])}
both = set(tail) & set(head)
same_amt = sum(tail[k][0] == head[k][0] for k in both)
print("ma trung giua cuoi 13/09 va dau 14/09:", len(both), "| cung so tien:", same_amt)
for k in sorted(both)[:8]:
    print("  ", k, "STT13", tail[k][1], "STT14", head[k][1])

# 3) các định dạng giờ khác ở dòng KHÔNG khớp mẫu chính
for day, rows in (("13/09", d13), ("14/09", d14)):
    no_main = [r for r in rows if not MAIN.search(r["TransactionDetails"])]
    other = [(r, OTHER.search(r["TransactionDetails"])) for r in no_main]
    other = [(r, m) for r, m in other
             if m and int(m.group(1)[:2]) < 24 and int(m.group(1)[2:4]) < 60 and int(m.group(1)[4:]) < 60]
    pre = sum(r["TransactionDetails"].lstrip().startswith("02009704") for r in no_main)
    mb = sum("MBVCB" in r["TransactionDetails"].upper() for r in no_main)
    print(f"{day}: khong khop mau chinh={len(no_main):,}"
          f" | co dang so.HHMMSS={len(other):,} | bat dau 02009704={pre:,} | MBVCB={mb:,}")
    print("   mau:", [m.group(0) for _, m in other[:8]])