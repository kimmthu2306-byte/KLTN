"""Chuẩn hóa nội dung chuyển khoản, đếm nội dung duy nhất, độ phủ top-k, ghi content_id cho từng dòng.
python 03_unique_contents.py data/processed/vcb_timed.csv 20240913=<csv13> 20240914=<csv14>"""
import os
import re
import sys
import pandas as pd
from common import load_joined, strip_accents

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TOKEN_WITH_DIGIT = re.compile(r"\S*\d\S*")
PREFIX = re.compile(r"\b(mbvcb|ft\d*|ibvcb|chuyen khoan|chuyen tien|ck|ct)\b")


def normalize(s: str) -> str:
    s = strip_accents(s).lower().replace('"', " ")
    s = TOKEN_WITH_DIGIT.sub(" ", s)      # bỏ mã giao dịch, số tài khoản, số điện thoại, ngày giờ
    s = re.sub(r"[^a-z\s]", " ", s)
    s = PREFIX.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def main():
    df = load_joined(sys.argv[1], sys.argv[2:])
    df["norm"] = df["text"].map(normalize)
    vc = df["norm"].value_counts()
    n, u = len(df), len(vc)
    print(f"\n{n:,} dòng, {u:,} nội dung chuẩn hóa duy nhất ({u / n:.1%}); rỗng: {(df['norm'] == '').sum():,}")
    cum = vc.cumsum() / n
    for k in (10, 100, 1_000, 10_000, 50_000):
        if k < u:
            print(f"  top {k:>6,} nội dung phủ {cum.iloc[k - 1]:.1%} số dòng")
    print(f"  nội dung chỉ xuất hiện 1 lần: {(vc == 1).sum():,} ({(vc == 1).sum() / u:.1%} số nội dung)")

    ids = {t: i for i, t in enumerate(vc.index)}
    df["content_id"] = df["norm"].map(ids)
    os.makedirs("data/processed", exist_ok=True)
    os.makedirs("reports/contents", exist_ok=True)
    df[["row_id", "content_id"]].to_csv("data/processed/row_content_id.csv", index=False)
    ex = df.drop_duplicates("content_id").set_index("content_id")["text"]
    pd.DataFrame({"content_id": range(u), "norm": vc.index, "count": vc.values,
                  "example": ex.reindex(range(u)).values}).to_csv(
        "reports/contents/unique_contents.csv", index=False, encoding="utf-8-sig")
    print("Đã ghi data/processed/row_content_id.csv và reports/contents/unique_contents.csv")


if __name__ == "__main__":
    main()
