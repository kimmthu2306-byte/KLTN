import csv, glob, sys
import pdfplumber
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DAYS = {
    "20240913": r"data\raw\pdf\--Thong tin ung ho qua STK VCB 0011001932418 ngay 13.09.2024.pdf",
    "20240914": r"data\raw\pdf\Thong tin ung ho qua STK VCB 0011001932418 ngay 14.09.2024.pdf",
}
OLD = {"20240913": 386402, "20240914": 205112}   # số dòng bản trích cũ

def read(day, folder):
    rows = []
    pat = rf"{folder}/Vietcombank-0011001932418-{day}-{day}_parsed_*.csv"
    for f in sorted(glob.glob(pat)):
        with open(f, encoding="utf-8-sig", newline="") as h:
            rows += list(csv.DictReader(h))
    return rows

for day, pdf in DAYS.items():
    rows = read(day, "data/interim/extracted")
    print(f"\n===== {day} =====")

    # 1) hồi quy số dòng
    print("so dong moi", len(rows), "| so dong cu", OLD[day],
          "| KHOP" if len(rows) == OLD[day] else "| LECH")

    # 2) STT
    stts = [int(r["STT"]) if r.get("STT", "").isdigit() else None for r in rows]
    ok = [s for s in stts if s is not None]
    gaps = [(a, b) for a, b in zip(ok, ok[1:]) if b != a + 1]
    print("khong_co_STT", stts.count(None), "| STT dau", ok[0], "| STT cuoi", ok[-1],
          "| so cho nhay", len(gaps), gaps[:10])

    # 3) trang cuối
    last_page_csv = max(int(r["PageId"]) for r in rows)
    with pdfplumber.open(pdf) as p:
        n = len(p.pages)
        print("so trang PDF", n, "| trang cuoi trong CSV", last_page_csv)
        print("--- text cuoi trang PDF cuoi ---")
        print((p.pages[n - 1].extract_text() or "")[-700:])
    print("--- dong cuoi trong CSV ---")
    print("STT", rows[-1]["STT"], "|", rows[-1]["Date"], "|", rows[-1]["TransactionDetails"][:150])