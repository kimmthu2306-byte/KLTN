#!/usr/bin/env python3
"""
Thống kê & kiểm tra chất lượng 11 file sao kê MTTQ (bão Yagi) đã chuyển từ PDF sang CSV.

Cách chạy:
    python src/profile_sao_ke.py --input data/raw/github --output reports/coverage
(--input là thư mục chứa các file *.csv, hoặc 1 file csv)

Đầu ra (thư mục --output):
    01_file_summary.csv    1 dòng / file: số dòng, số trang, tổng thu/chi, số dư đầu-cuối, các cờ lỗi
    02_page_stats.csv      1 dòng / (file, trang): số dòng mỗi trang, tổng tiền -> để đối chiếu với PDF
    03_page_gaps.csv       các trang bị thiếu trong dải trang của từng tài khoản
    04_row_issues.csv      từng dòng nghi lỗi (lệch số dư, thiếu mã tham chiếu, số tiền lạ, ngày ngoài khoảng ...)
    05_cross_file.csv      kiểm tra liên tục giữa các file cùng tài khoản (số dư, trang, trùng lặp chồng lấn)
    06_daily_totals.csv    tổng tiền & số giao dịch theo (tài khoản, ngày) - dùng cho EDA/đối chiếu
    clean_all.parquet/.csv gộp toàn bộ dữ liệu đã chuẩn hóa kiểu (chưa loại dòng nào)
"""
import argparse
import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

TOL = 0.5  # sai số cho phép khi so số dư (đơn vị VND)
PERIOD = ["bank", "account", "fname_start", "fname_end"]  # 1 PDF = 1 kỳ sao kê

# Tên file: Bank-Account-YYYYMMDD-YYYYMMDD_parsed_NNN.csv
FNAME_RE = re.compile(
    r"^(?P<bank>[A-Za-z]+)-(?P<account>[\w]+)-(?P<start>\d{8})(?:-(?P<end>\d{8}))?"
    r"(?:_parsed_(?P<part>\d+))?\.csv$"
)
VN_DIACRITICS = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)


# ----------------------------------------------------------------------------
# Đọc & chuẩn hóa
# ----------------------------------------------------------------------------
def parse_money(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """'34,020,836,520' -> 34020836520.0. Trả về (giá trị, cờ_không_parse_được)."""
    raw = s.fillna("").astype(str).str.strip()
    cleaned = raw.str.replace(",", "", regex=False)
    val = pd.to_numeric(cleaned.mask(cleaned == ""), errors="coerce")
    bad = (raw != "") & val.isna()
    return val, bad


def load_one(path: Path) -> pd.DataFrame:
    m = FNAME_RE.match(path.name)
    meta = m.groupdict() if m else {}
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df.columns = [c.strip() for c in df.columns]
    df.insert(0, "row_in_file", np.arange(1, len(df) + 1))  # thứ tự gốc trong file
    df.insert(0, "file", path.name)
    df["bank"] = meta.get("bank", "")
    df["account"] = meta.get("account", "")
    df["fname_start"] = pd.to_datetime(meta.get("start"), format="%Y%m%d", errors="coerce")
    df["fname_end"] = pd.to_datetime(
        meta.get("end") or meta.get("start"), format="%Y%m%d", errors="coerce"
    )

    df["page"] = pd.to_numeric(df["PageId"], errors="coerce")
    df["date"] = pd.to_datetime(df["Date"], format="%d/%m/%Y", errors="coerce")
    df["debit"], df["debit_bad"] = parse_money(df["DebitAmount"])
    df["credit"], df["credit_bad"] = parse_money(df["CreditAmount"])
    df["balance"], df["balance_bad"] = parse_money(df["Balance"])
    df["ref"] = df["ReferenceNumber"].str.strip()
    df["text"] = df["TransactionDetails"].fillna("")
    return df


# ----------------------------------------------------------------------------
# Kiểm tra mức dòng trong 1 file
# ----------------------------------------------------------------------------
def row_checks(df: pd.DataFrame) -> pd.DataFrame:
    """Gắn các cờ lỗi cho từng dòng (giả định thứ tự dòng = thứ tự trong sao kê)."""
    df = df.copy()
    net = df["credit"].fillna(0) - df["debit"].fillna(0)
    expected_bal = df["balance"].shift(1) + net
    df["bal_diff"] = df["balance"] - expected_bal  # dòng đầu tiên = NaN
    df["flag_balance_break"] = df["bal_diff"].abs() > TOL

    ref_rate = (df["ref"] != "").mean()
    bal_rate = df["balance"].notna().mean()
    has_key = (ref_rate > 0.5) or (bal_rate > 0.5)  # có mã tham chiếu hoặc số dư để phân biệt các dòng
    df["has_unique_key"] = has_key
    # Nếu cả file không có mã tham chiếu (vd Vietinbank) thì thiếu mã không phải lỗi từng dòng
    df["flag_no_ref"] = (df["ref"] == "") & (ref_rate > 0.5)
    df["flag_bad_number"] = df[["debit_bad", "credit_bad", "balance_bad"]].any(axis=1)
    df["flag_no_amount"] = df["credit"].isna() & df["debit"].isna()
    df["flag_both_amount"] = df["credit"].notna() & df["debit"].notna()
    df["flag_neg_or_zero"] = (df["credit"] <= 0) | (df["debit"] <= 0)
    df["flag_bad_date"] = df["date"].isna()
    df["flag_date_outside_fname"] = (
        df["date"].notna()
        & df["fname_start"].notna()
        & ((df["date"] < df["fname_start"]) | (df["date"] > df["fname_end"]))
    )
    df["flag_date_backwards"] = df["date"] < df["date"].shift(1)  # ngày lùi so với dòng trước
    df["flag_page_backwards"] = df["page"] < df["page"].shift(1)
    df["flag_short_text"] = df["text"].str.strip().str.len() < 6
    df["flag_nonascii"] = df["text"].str.contains(r"[^\x00-\x7F]", regex=True)
    df["flag_nfd"] = df["text"].map(lambda t: unicodedata.normalize("NFC", t) != t)
    df["flag_dup_ref_in_file"] = df["ref"].ne("") & df.duplicated(["ref"], keep=False)
    df["dup_identical"] = df.duplicated(
        ["date", "ref", "text", "debit", "credit", "balance"], keep=False
    )
    # Không có khóa -> hai dòng giống hệt có thể là 2 khoản ủng hộ thật, chỉ coi là lỗi khi có khóa
    df["flag_dup_full_row"] = df["dup_identical"] & has_key
    # Dòng giống hệt dòng liền trước nhưng sang trang mới: dấu hiệu lặp dòng do ngắt trang khi chuyển PDF
    same_prev = (
        (df["date"] == df["date"].shift(1)) & (df["text"] == df["text"].shift(1))
        & (df["credit"].fillna(-1) == df["credit"].shift(1).fillna(-1))
        & (df["ref"] == df["ref"].shift(1))
        & (df["balance"].fillna(-1) == df["balance"].shift(1).fillna(-1))
    )
    df["flag_dup_across_pagebreak"] = same_prev & (df["page"] != df["page"].shift(1))
    return df


FLAG_COLS = [
    "flag_balance_break", "flag_no_ref", "flag_bad_number", "flag_no_amount",
    "flag_both_amount", "flag_neg_or_zero", "flag_bad_date", "flag_date_outside_fname",
    "flag_date_backwards", "flag_page_backwards", "flag_short_text", "flag_dup_ref_in_file",
    "flag_dup_full_row",
    "flag_dup_across_pagebreak",
]  # (nonascii / nfd là thông tin về văn bản, không tính là lỗi)


# ----------------------------------------------------------------------------
# Tóm tắt theo file / theo trang
# ----------------------------------------------------------------------------
def summarize_file(df: pd.DataFrame) -> dict:
    first, last = df.iloc[0], df.iloc[-1]
    net_first = (first["credit"] if pd.notna(first["credit"]) else 0) - (
        first["debit"] if pd.notna(first["debit"]) else 0
    )
    opening = first["balance"] - net_first  # số dư đầu kỳ suy ra từ dòng đầu
    sum_cr, sum_db = df["credit"].sum(), df["debit"].sum()
    pages = df["page"].dropna().astype(int)
    page_cnt = df.groupby("page").size()
    nz = df["text"].str.strip() != ""

    return {
        "file": df["file"].iloc[0],
        "bank": df["bank"].iloc[0],
        "account": df["account"].iloc[0],
        "fname_start": df["fname_start"].iloc[0].date() if pd.notna(df["fname_start"].iloc[0]) else None,
        "fname_end": df["fname_end"].iloc[0].date() if pd.notna(df["fname_end"].iloc[0]) else None,
        "n_rows": len(df),
        "date_min": df["date"].min().date() if df["date"].notna().any() else None,
        "date_max": df["date"].max().date() if df["date"].notna().any() else None,
        "n_distinct_dates": df["date"].nunique(),
        "page_min": int(pages.min()) if len(pages) else None,
        "page_max": int(pages.max()) if len(pages) else None,
        "n_pages_present": pages.nunique(),
        "n_pages_expected": int(pages.max() - pages.min() + 1) if len(pages) else None,
        "rows_per_page_median": float(page_cnt.median()),
        "rows_per_page_min": int(page_cnt.min()),
        "rows_per_page_max": int(page_cnt.max()),
        "n_debit_rows": int(df["debit"].notna().sum()),
        "n_credit_rows": int(df["credit"].notna().sum()),
        "sum_credit": sum_cr,
        "sum_debit": sum_db,
        "opening_balance_inferred": opening,
        "closing_balance": last["balance"],
        # Nếu không mất/dư dòng: opening + Σcredit - Σdebit == closing
        "balance_reconcile_diff": opening + sum_cr - sum_db - last["balance"],
        "n_balance_checkable": int(df["bal_diff"].notna().sum()),  # 0 => KHÔNG kiểm tra được (thiếu số dư)
        "n_balance_breaks": int(df["flag_balance_break"].sum()),
        "credit_min": df["credit"].min(),
        "credit_median": df["credit"].median(),
        "credit_p99": df["credit"].quantile(0.99),
        "credit_max": df["credit"].max(),
        "n_no_ref": int(df["flag_no_ref"].sum()),
        "n_dup_ref_in_file": int(df["flag_dup_ref_in_file"].sum()),
        "has_unique_key": bool(df["has_unique_key"].iloc[0]),
        "n_identical_rows": int(df["dup_identical"].sum()),
        "n_dup_across_pagebreak": int(df["flag_dup_across_pagebreak"].sum()),
        "n_bad_number": int(df["flag_bad_number"].sum()),
        "n_bad_date": int(df["flag_bad_date"].sum()),
        "n_date_outside_fname": int(df["flag_date_outside_fname"].sum()),
        "n_date_backwards": int(df["flag_date_backwards"].sum()),
        "n_short_text": int(df["flag_short_text"].sum()),
        "pct_text_with_diacritics": round(100 * df.loc[nz, "text"].str.contains(VN_DIACRITICS).mean(), 2),
        "n_nonascii_text": int(df["flag_nonascii"].sum()),
        "n_nfd_text": int(df["flag_nfd"].sum()),
        "cols_all_empty": ",".join(
            c for c in ["Time", "DocumentNumber", "ReferenceNumber", "DebitAmount", "CreditAmount", "Balance", "OffsetAccount"]
            if c in df and (df[c].str.strip() == "").all()
        ),
    }


def page_stats(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("page", dropna=False)
    out = g.agg(
        n_rows=("row_in_file", "size"),
        first_row=("row_in_file", "min"),
        last_row=("row_in_file", "max"),
        sum_credit=("credit", "sum"),
        sum_debit=("debit", "sum"),
        n_balance_breaks=("flag_balance_break", "sum"),
        n_no_ref=("flag_no_ref", "sum"),
    ).reset_index()
    out.insert(0, "file", df["file"].iloc[0])
    return out


# ----------------------------------------------------------------------------
# Kiểm tra liên file (cùng tài khoản)
# ----------------------------------------------------------------------------
def account_page_gaps(df_all: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (bank, acc, st, en), g in df_all.groupby(PERIOD, dropna=False):
        pages = np.sort(g["page"].dropna().astype(int).unique())
        for a, b in zip(pages[:-1], pages[1:]):
            if b - a > 1:
                rows.append({"bank": bank, "account": acc, "fname_start": st, "fname_end": en,
                             "missing_from": a + 1, "missing_to": b - 1, "n_missing": b - a - 1})
    return pd.DataFrame(rows, columns=["bank", "account", "fname_start", "fname_end",
                                       "missing_from", "missing_to", "n_missing"])


def cross_file_checks(summ: pd.DataFrame, df_all: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (bank, acc, _st, _en), s in summ.groupby(PERIOD, dropna=False):
        s = s.sort_values(["page_min", "file"]).reset_index(drop=True)
        for i in range(len(s) - 1):
            a, b = s.iloc[i], s.iloc[i + 1]
            fa = df_all[(df_all["file"] == a["file"]) & (df_all["ref"] != "")]
            fb = df_all[(df_all["file"] == b["file"]) & (df_all["ref"] != "")]
            key = ["ref", "credit", "balance"]
            ov = fa.merge(fb, on=key, how="inner") if len(fa) and len(fb) else fa.iloc[:0]
            rows.append({
                "bank": bank, "account": acc, "file_a": a["file"], "file_b": b["file"],
                "closing_a": a["closing_balance"],
                "opening_b_inferred": b["opening_balance_inferred"],
                "balance_chain_diff": b["opening_balance_inferred"] - a["closing_balance"],
                "page_max_a": a["page_max"], "page_min_b": b["page_min"],
                "page_gap": b["page_min"] - a["page_max"] - 1,  # <0: chồng trang, 0: liền nhau, >0: thiếu
                "n_overlap_rows": len(ov),
            })
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/raw/github",
                    help="thư mục chứa csv hoặc 1 file csv")
    ap.add_argument("--output", default="reports/coverage",
                    help="thư mục lưu báo cáo coverage")
    args = ap.parse_args()

    p = Path(args.input)
    if p.is_file():
        files = [p]
    else:
        files = sorted(f for f in p.glob("*.csv") if not f.stem.endswith("_flagged"))
        parsed = [f for f in files if "_parsed_" in f.name]
        files = parsed or files   # ưu tiên file *_parsed_NNN.csv do pdf2csv_saoke.py tạo
    if not files:
        raise SystemExit(f"Không thấy file csv trong {p}")
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    parts, summaries, pstats = [], [], []
    for f in files:
        df = row_checks(load_one(f))
        parts.append(df)
        summaries.append(summarize_file(df))
        pstats.append(page_stats(df))
        print(f"[ok] {f.name}: {len(df):,} dòng")

    df_all = pd.concat(parts, ignore_index=True)
    summ = pd.DataFrame(summaries)
    pg = pd.concat(pstats, ignore_index=True)

    # Dòng nghi lỗi
    df_all["any_flag"] = df_all[FLAG_COLS].any(axis=1)
    issues = df_all[df_all["any_flag"]].copy()
    issues["flags"] = issues[FLAG_COLS].apply(
        lambda r: ",".join(c.replace("flag_", "") for c in FLAG_COLS if r[c]), axis=1
    )
    issues_out = issues[["file", "row_in_file", "page", "Date", "ref", "text", "credit",
                         "debit", "balance", "bal_diff", "flags"]]

    gaps = account_page_gaps(df_all)
    cross = cross_file_checks(summ, df_all)

    # Trùng lặp giữa các file (cùng tài khoản)
    dup_cross = df_all[df_all["ref"] != ""].duplicated(
        ["bank", "account", "ref", "credit", "balance"], keep=False
    )
    n_dup_cross = int(dup_cross.sum())

    daily = (
        df_all.groupby(["bank", "account", "date"])
        .agg(n_tx=("credit", "size"), sum_credit=("credit", "sum"), sum_debit=("debit", "sum"))
        .reset_index()
    )

    summ.to_csv(out / "01_file_summary.csv", index=False, encoding="utf-8-sig")
    pg.to_csv(out / "02_page_stats.csv", index=False, encoding="utf-8-sig")
    gaps.to_csv(out / "03_page_gaps.csv", index=False, encoding="utf-8-sig")
    issues_out.to_csv(out / "04_row_issues.csv", index=False, encoding="utf-8-sig")
    cross.to_csv(out / "05_cross_file.csv", index=False, encoding="utf-8-sig")
    daily.to_csv(out / "06_daily_totals.csv", index=False, encoding="utf-8-sig")
    keep = ["file", "bank", "account", "row_in_file", "page", "date", "ref", "text",
            "debit", "credit", "balance"]
    df_all[keep].to_csv(out / "clean_all.csv", index=False, encoding="utf-8-sig")
    try:
        df_all[keep].to_parquet(out / "clean_all.parquet", index=False)
    except Exception:
        pass  # không có pyarrow thì bỏ qua

    # ---- In báo cáo ngắn ----
    pd.set_option("display.width", 200, "display.max_columns", 30, "display.float_format", "{:,.0f}".format)
    print("\n=== TỔNG QUAN ===")
    print(f"Số file: {len(files)} | tổng dòng: {len(df_all):,} | tổng thu: {df_all['credit'].sum():,.0f} VND"
          f" | tổng chi: {df_all['debit'].sum():,.0f} VND")
    print(f"Ngày: {df_all['date'].min().date()} -> {df_all['date'].max().date()}")
    print("\n=== MỖI FILE ===")
    print(summ[["file", "n_rows", "page_min", "page_max", "n_pages_present", "n_pages_expected",
                "sum_credit", "balance_reconcile_diff", "n_balance_checkable", "n_balance_breaks", "n_no_ref"]].to_string(index=False))
    print("\n=== SỐ DÒNG BỊ CỜ THEO LOẠI ===")
    print(df_all[FLAG_COLS].sum().to_string())
    print(f"\nTrùng (ref, credit, balance) giữa các dòng của cùng tài khoản: {n_dup_cross}")
    print(f"Trang thiếu trong dải trang của tài khoản: {int(gaps['n_missing'].sum()) if len(gaps) else 0}")
    print(f"\nĐã ghi báo cáo vào: {out.resolve()}")


if __name__ == "__main__":
    main()