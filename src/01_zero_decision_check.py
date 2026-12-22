"""Tìm các dòng cùng số quyết định với 19 dòng 0 VND, và liệt kê toàn bộ dòng 0 VND.
python 01_zero_decision_check.py data/processed/vcb_timed.csv 20240913=<csv13> 20240914=<csv14>"""
import os
import sys
from common import load_joined, strip_accents

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

KEY = "2746/QD-MTTW-BVDTW"
df = load_joined(sys.argv[1], sys.argv[2:])
key_text = df["text"].map(lambda s: strip_accents(s).upper().replace(" ", ""))
hit = df[key_text.str.contains(KEY.replace(" ", ""), regex=False)]
print(f"\nDòng chứa '{KEY}': {len(hit):,}")
if len(hit):
    print("Phân bố số tiền (top 10):")
    print(hit["amount"].value_counts().head(10).to_string())
    print(f"Số dòng 0 VND trong nhóm này: {(hit['amount'] == 0).sum():,}")
    print(hit.loc[hit["amount"] != 0, ["day", "STT", "PageId", "amount", "text"]].head(10).to_string(index=False))

zero = df[df["amount"] == 0]
print(f"\nTổng dòng 0 VND: {len(zero):,}, nội dung khác nhau: {zero['text'].nunique():,}")
print(zero[["day", "STT", "PageId", "time_source"]].head(25).to_string(index=False))
os.makedirs("reports/coverage", exist_ok=True)
zero.to_csv("reports/coverage/zero_amount_rows.csv", index=False, encoding="utf-8-sig")
print("\nĐã ghi reports/coverage/zero_amount_rows.csv")
