"""
Kiểm chứng độ chính xác trích xuất PDF -> CSV (mục 2.3), cho VCB 13/09 + 14/09.

Quy trình 4 lệnh (chạy từ thư mục gốc KLTN):

  python src/validate/accuracy.py selftest   # thử PyMuPDF đọc được bảng PDF thật chưa
  python src/validate/accuracy.py sample     # lấy mẫu      -> data/annotation/accuracy_sample.csv
  python src/validate/accuracy.py compare    # trích lại bằng PyMuPDF, so từng trường
                                             #   -> data/annotation/accuracy_compare.csv
                                             #   -> data/annotation/accuracy_adjudicate.csv
  (BẠN mở accuracy_adjudicate.csv, đối chiếu từng dòng với PDF, điền cột verdict)
  python src/validate/accuracy.py review     # HTML + ảnh cắt vùng dòng mẫu để chấm nhanh
  python src/validate/accuracy.py report     # tỷ lệ lỗi + khoảng tin cậy Wilson
                                             #   -> reports/accuracy/accuracy_summary.txt

Mẫu gồm hai phần có vai trò khác nhau:
  - 'random'    : mẫu ngẫu nhiên đơn giản, dùng cho tỷ lệ lỗi CHÍNH (ước lượng không chệch).
  - các loại còn lại (strat, top_amount, boundary, zero): mẫu chọn có chủ đích để TÌM kiểu
    lỗi (theo ngày x kênh, số tiền lớn, dòng đầu/cuối trang, số tiền 0). Báo riêng, không
    cộng vào tỷ lệ chính.

Ý nghĩa của "so với PyMuPDF": hai công cụ (pdfplumber/pdfminer và MuPDF) đọc chữ độc lập
nhau, nên chỗ KHÁC nhau chắc chắn có vấn đề ở một trong hai. Chỗ GIỐNG nhau chưa chứng
minh đúng (cả hai có thể cùng sai, hoặc PDF gốc sai). Vì vậy mọi chỗ khác nhau phải được
bạn xác nhận bằng mắt trên PDF.

Giá trị cột verdict (điền chữ thường, đúng chính tả):
    pipeline_sai     pipeline (CSV) sai so với PDF
    tham_chieu_sai   PyMuPDF đọc sai, CSV đúng
    tuong_duong      hai bên khác cách viết nhưng cùng nghĩa (không tính là lỗi)
    khong_ro         không xác định được (tính vào cận trên của tỷ lệ lỗi)
Cột error_type gợi ý: chu_dinh, tach_thua, thieu_ky_tu, thua_ky_tu, ngat_trang, sai_so, khac
"""
import argparse
import csv
import difflib
import html
import math
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXT = Path("data/interim/extracted")
TIMED = Path("data/processed/vcb_timed.csv")
ANN = Path("data/annotation")
REP = Path("reports/accuracy")
ACC = "Vietcombank-0011001932418"
PDFS = {
    "20240913": "data/raw/pdf/--Thong tin ung ho qua STK VCB 0011001932418 ngay 13.09.2024.pdf",
    "20240914": "data/raw/pdf/Thong tin ung ho qua STK VCB 0011001932418 ngay 14.09.2024.pdf",
}
SEED = 42
FIELDS = ("page", "date", "amount", "details")
DATE_RX = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
VERDICTS = ("pipeline_sai", "tham_chieu_sai", "tuong_duong", "khong_ro")
ERROR_SOURCES = ("trich_xuat", "nguon_pdf", "khong_ro")
ADJ_COLUMNS = ("sample_id", "sample_type", "day", "STT", "PageId", "field",
               "pipeline_value", "reference_value", "diff_hint", "error_type_goi_y",
               "verdict", "error_type", "error_source", "note")


# ------------------------------------------------------------------ tiện ích
def norm_ws(s):
    s = unicodedata.normalize("NFC", s or "").replace('"', " ")
    return re.sub(r"\s+", " ", s.replace("\n", " ")).strip()


def compact(s):
    return re.sub(r"\s+", "", norm_ws(s))


def digits(s):
    return re.sub(r"\D", "", s or "")


def date_tuple(s):
    m = DATE_RX.search(s or "")
    return tuple(int(x) for x in m.groups()) if m else None


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - half) / den), min(1.0, (centre + half) / den)


def read_adjudicate(path):
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=ADJ_COLUMNS)
    try:
        d = pd.read_csv(path, dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=ADJ_COLUMNS)
    for c in ADJ_COLUMNS:
        if c not in d.columns:
            d[c] = ""
    d = d[list(ADJ_COLUMNS)]
    return d


def diff_hint(a, b, ctx=10, maxn=3):
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    parts = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        parts.append(f"{a[max(0, i1 - ctx):i1]}[{a[i1:i2]}→{b[j1:j2]}]{a[i2:i2 + ctx]}")
        if len(parts) >= maxn:
            break
    return " | ".join(parts)


def get_pymupdf():
    try:
        import pymupdf as m
    except ImportError:
        try:
            import fitz as m
        except ImportError:
            sys.exit("Chưa cài PyMuPDF: .\\.venv\\Scripts\\python.exe -m pip install pymupdf")
    return m


# ------------------------------------------------------- đọc bảng bằng PyMuPDF
def is_header(cells):
    c0 = norm_ws(cells[0]).lower() if cells else ""
    c1 = norm_ws(cells[1]).lower() if len(cells) > 1 else ""
    return c0 == "stt" or "ngay giao dich" in unicodedata.normalize("NFD", c1).encode(
        "ascii", "ignore").decode()


def parsed_rows(doc, pno, cache):
    """Các dòng bảng của trang pno (1-based), dạng {stt, date, amount, details}."""
    if pno in cache:
        return cache[pno]
    rows = []
    if 1 <= pno <= doc.page_count:
        page = doc.load_page(pno - 1)
        if not hasattr(page, "find_tables"):
            sys.exit("Bản PyMuPDF này không có find_tables (cần >= 1.23). Cập nhật: pip install -U pymupdf")
        try:
            tabs = sorted(page.find_tables().tables, key=lambda t: t.bbox[1])
        except Exception:
            tabs = []
        for tab in tabs:
            for cells in tab.extract():
                cells = ["" if c is None else str(c) for c in cells]
                if not any(c.strip() for c in cells) or is_header(cells):
                    continue
                s = cells[0].strip()
                rows.append({
                    "stt": int(s) if s.isdigit() else None,
                    "date": cells[1] if len(cells) > 1 else "",
                    "amount": cells[2] if len(cells) > 2 else "",
                    "details": "\n".join(cells[3:]) if len(cells) > 3 else "",
                })
    cache[pno] = rows
    return rows


def locate(doc, pno, stt, cache):
    """Tìm bản ghi theo STT quanh trang pno; ghép phần nối tiếp (kể cả sang trang sau)."""
    for p in (pno, pno - 1, pno + 1):
        rows = parsed_rows(doc, p, cache)
        for i, r in enumerate(rows):
            if r["stt"] != stt:
                continue
            details, cur, rws, j, hops = r["details"], p, rows, i + 1, 0
            while True:
                while j < len(rws) and rws[j]["stt"] is None:
                    details += "\n" + rws[j]["details"]
                    j += 1
                if j < len(rws) or hops >= 2 or cur + 1 > doc.page_count:
                    break
                cur, hops, j = cur + 1, hops + 1, 0
                rws = parsed_rows(doc, cur, cache)
                if not rws:
                    break
            return {"found_page": p, "date": r["date"], "amount": r["amount"], "details": details}
    return None


# --------------------------------------------------------------------- selftest
def cmd_selftest(a):
    m = get_pymupdf()
    print("PyMuPDF:", getattr(m, "VersionBind", getattr(m, "__version__", "?")))
    day = sorted(PDFS)[0]
    if not Path(PDFS[day]).exists():
        sys.exit(f"Không thấy PDF: {PDFS[day]}")
    doc = m.open(PDFS[day])
    print("Số trang:", doc.page_count)
    for pno in (1, 5587):
        cache = {}
        rows = parsed_rows(doc, pno, cache)
        print(f"\nTrang {pno}: {len(rows)} dòng bảng đọc được")
        for r in rows[:4]:
            print(f"  stt={r['stt']} | date={r['date']!r} | amount={r['amount']!r} "
                  f"| độ dài nội dung={len(r['details'])}")
        if not rows:
            print("  KHÔNG đọc được dòng nào: find_tables không nhận ra bảng trang này.")
    print("\nNếu stt/date/amount ở trên đúng và có dòng, có thể chạy lệnh sample + compare.")


# ----------------------------------------------------------------------- sample
def cmd_sample(a):
    t = pd.read_csv(TIMED, dtype=str, keep_default_na=False)
    t["STT"] = t["STT"].astype(int)
    t["PageId"] = t["PageId"].astype(int)
    t["amount"] = pd.to_numeric(t["amount"], errors="coerce")
    t = t.sort_values(["day", "STT"]).reset_index(drop=True)
    same_next = t["day"] == t["day"].shift(-1)
    same_prev = t["day"] == t["day"].shift(1)
    t["last_on_page"] = ~same_next | (t["PageId"] != t["PageId"].shift(-1))
    t["first_on_page"] = ~same_prev | (t["PageId"] != t["PageId"].shift(1))

    rng = np.random.default_rng(SEED)
    picked = {}                      # chỉ số dòng -> (sample_type, stratum)

    def take(idx, typ, stratum):
        for i in idx:
            if int(i) not in picked:
                picked[int(i)] = (typ, stratum)

    take(rng.choice(len(t), size=min(a.n_random, len(t)), replace=False), "random", "random")

    free = ~t.index.isin(list(picked))
    for (day, ch), g in t[free].groupby(["day", "channel"]):
        k = min(a.per_stratum, len(g))
        take(rng.choice(g.index.values, size=k, replace=False), "strat", f"{day}|{ch}")

    free = ~t.index.isin(list(picked))
    take(t[free].nlargest(a.n_top, "amount").index, "top_amount", "top_amount")

    free = ~t.index.isin(list(picked))
    for col, name in (("last_on_page", "cuoi_trang"), ("first_on_page", "dau_trang")):
        g = t[free & t[col]]
        k = min(a.n_boundary // 2, len(g))
        if k:
            take(rng.choice(g.index.values, size=k, replace=False), "boundary", name)

    free = ~t.index.isin(list(picked))
    take(t[free & (t["amount"] == 0)].index, "zero", "amount_0")

    sel = t.loc[sorted(picked)].copy()
    sel["sample_type"] = [picked[i][0] for i in sel.index]
    sel["stratum"] = [picked[i][1] for i in sel.index]

    want = {(r.day, int(r.STT)): i for i, r in sel.iterrows()}
    raw = {}
    for day in sorted(sel["day"].unique()):
        for f in sorted(EXT.glob(f"{ACC}-{day}-{day}_parsed_*.csv")):
            with open(f, encoding="utf-8-sig", newline="") as h:
                for r in csv.DictReader(h):
                    s = r.get("STT", "")
                    if s.isdigit() and (day, int(s)) in want:
                        raw[(day, int(s))] = (r["Date"], r["CreditAmount"], r["TransactionDetails"])
    sel["Date"] = [raw.get((r.day, int(r.STT)), ("", "", ""))[0] for r in sel.itertuples()]
    sel["CreditAmount"] = [raw.get((r.day, int(r.STT)), ("", "", ""))[1] for r in sel.itertuples()]
    sel["TransactionDetails"] = [raw.get((r.day, int(r.STT)), ("", "", ""))[2] for r in sel.itertuples()]
    missing = int((sel["TransactionDetails"] == "").sum())

    sel = sel.sort_values(["day", "PageId", "STT"]).reset_index(drop=True)
    sel.insert(0, "sample_id", [f"S{i + 1:04d}" for i in range(len(sel))])
    cols = ["sample_id", "sample_type", "stratum", "day", "STT", "PageId", "last_on_page",
            "first_on_page", "channel", "Date", "CreditAmount", "TransactionDetails"]
    ANN.mkdir(parents=True, exist_ok=True)
    sel[cols].to_csv(ANN / "accuracy_sample.csv", index=False, encoding="utf-8")

    print(f"Đã ghi {ANN / 'accuracy_sample.csv'}: {len(sel):,} dòng, "
          f"{sel[['day', 'PageId']].drop_duplicates().shape[0]:,} trang PDF khác nhau")
    print(sel["sample_type"].value_counts().to_string())
    if missing:
        print(f"CẢNH BÁO: {missing} dòng mẫu không tìm lại được nội dung trong CSV trích.")
    print("Lưu ý: file này chứa nội dung chuyển khoản (có tên người). Nằm trong data/ nên không commit.")


# ---------------------------------------------------------------------- compare
def cmd_compare(a):
    m = get_pymupdf()
    s = pd.read_csv(ANN / "accuracy_sample.csv", dtype=str, keep_default_na=False)
    comp, adj = [], []
    for day, g in s.groupby("day"):
        doc = m.open(PDFS[day])
        cache = {}
        print(f"{day}: {len(g)} dòng mẫu")
        for r in g.itertuples():
            stt, page = int(r.STT), int(r.PageId)
            ref = locate(doc, page, stt, cache)
            base = {"sample_id": r.sample_id, "sample_type": r.sample_type, "day": day,
                    "STT": stt, "PageId": page}
            if ref is None:
                comp.append({**base, "found": 0, "found_page": "", "page_ok": 0, "date_ok": 0,
                             "amount_ok": 0, "details_status": "not_found", "details_sim": ""})
                adj.append({**base, "field": "row", "pipeline_value": f"STT {stt} trang {page}",
                            "reference_value": "(PyMuPDF không tìm thấy dòng này)",
                            "diff_hint": "", "error_type_goi_y": "", "verdict": "",
                            "error_type": "", "error_source": "", "note": ""})
                continue
            page_ok = int(ref["found_page"] == page)
            date_ok = int(date_tuple(r.Date) is not None and date_tuple(r.Date) == date_tuple(ref["date"]))
            ref_amt = digits(re.sub(r",\d{1,2}$", "", (ref["amount"] or "").strip()))
            amount_ok = int(bool(digits(r.CreditAmount)) and digits(r.CreditAmount) == ref_amt)
            a_txt, b_txt = norm_ws(r.TransactionDetails), norm_ws(ref["details"])
            if a_txt == b_txt:
                dstat, sim = "ok", 1.0
            elif compact(r.TransactionDetails) == compact(ref["details"]):
                dstat, sim = "spacing_only", 1.0
            else:
                dstat = "differs"
                sim = difflib.SequenceMatcher(None, compact(r.TransactionDetails),
                                              compact(ref["details"])).ratio()
            comp.append({**base, "found": 1, "found_page": ref["found_page"], "page_ok": page_ok,
                         "date_ok": date_ok, "amount_ok": amount_ok, "details_status": dstat,
                         "details_sim": f"{sim:.3f}"})

            def add(field, pv, rv, hint="", sug=""):
                adj.append({**base, "field": field, "pipeline_value": pv, "reference_value": rv,
                            "diff_hint": hint, "error_type_goi_y": sug, "verdict": "",
                            "error_type": "", "error_source": "", "note": ""})
            if not page_ok:
                add("page", page, ref["found_page"], sug="ngat_trang")
            if not date_ok:
                add("date", r.Date, ref["date"].strip(), sug="khac")
            if not amount_ok:
                add("amount", r.CreditAmount, ref["amount"].strip(), sug="sai_so")
            if dstat != "ok":
                if dstat == "spacing_only":
                    sug = "chu_dinh" if len(a_txt.split()) < len(b_txt.split()) else "tach_thua"
                elif str(r.last_on_page).lower() == "true" or str(r.first_on_page).lower() == "true":
                    sug = "ngat_trang"
                else:
                    sug = "thieu_ky_tu" if len(compact(r.TransactionDetails)) < len(compact(ref["details"])) \
                        else "thua_ky_tu"
                add("details", a_txt, b_txt, diff_hint(a_txt, b_txt), sug)

    c = pd.DataFrame(comp)
    c.to_csv(ANN / "accuracy_compare.csv", index=False, encoding="utf-8")
    d = pd.DataFrame(adj, columns=ADJ_COLUMNS)
    d.to_csv(ANN / "accuracy_adjudicate.csv", index=False, encoding="utf-8")

    print(f"\nĐã ghi {ANN / 'accuracy_compare.csv'} và {ANN / 'accuracy_adjudicate.csv'}")
    print(f"Không tìm thấy dòng trong PyMuPDF: {int((c['found'] == 0).sum())}/{len(c)}")
    ok = c[c["found"] == 1]
    for col in ("page_ok", "date_ok", "amount_ok"):
        print(f"  {col:10s} khớp tự động: {int(ok[col].sum()):,}/{len(ok):,}")
    print("  details    :", ok["details_status"].value_counts().to_dict())
    print(f"\nCần bạn xác nhận bằng mắt: {len(d)} mục trong accuracy_adjudicate.csv "
          f"(điền cột verdict, và error_type nếu là pipeline_sai).")


# ----------------------------------------------------------------------- review
def cmd_review(a):
    m = get_pymupdf()
    sample = pd.read_csv(ANN / "accuracy_sample.csv", dtype=str, keep_default_na=False)
    compare = pd.read_csv(ANN / "accuracy_compare.csv", dtype=str, keep_default_na=False)
    comp_by_id = compare.set_index("sample_id").to_dict("index")

    crop_dir = ANN / "crops"
    crop_dir.mkdir(parents=True, exist_ok=True)
    cards = []

    for r in sample.itertuples():
        day, stt, page = r.day, int(r.STT), int(r.PageId)
        doc = m.open(PDFS[day])
        pdf_page = doc.load_page(page - 1)
        matches = pdf_page.search_for(str(stt))
        if matches:
            rect = matches[0]
            clip = m.Rect(
                max(0, rect.x0 - 20),
                max(0, rect.y0 - 25),
                min(pdf_page.rect.width, rect.x1 + 575),
                min(pdf_page.rect.height, rect.y1 + 85),
            )
        else:
            clip = pdf_page.rect

        crop = crop_dir / f"{r.sample_id}.png"
        pix = pdf_page.get_pixmap(matrix=m.Matrix(2, 2), clip=clip, alpha=False)
        pix.save(str(crop))

        info = comp_by_id.get(r.sample_id, {})
        pipeline = {
            "STT": r.STT,
            "Trang": r.PageId,
            "Ngày": r.Date,
            "Số tiền": r.CreditAmount,
            "Diễn giải": r.TransactionDetails,
        }
        reference = {
            "Trang đọc được": info.get("found_page", ""),
            "Page khớp": info.get("page_ok", ""),
            "Ngày khớp": info.get("date_ok", ""),
            "Số tiền khớp": info.get("amount_ok", ""),
            "Diễn giải": info.get("details_status", ""),
        }
        cards.append(
            "<section>"
            f"<h2>{html.escape(r.sample_id)} - {html.escape(r.sample_type)} - "
            f"{html.escape(day)} STT {html.escape(str(stt))} trang {html.escape(str(page))}</h2>"
            "<div class=\"grid\">"
            "<table><tr><th colspan=\"2\">CSV trích xuất</th></tr>"
            + "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>"
                      for k, v in pipeline.items())
            + "</table>"
            "<table><tr><th colspan=\"2\">PyMuPDF / trang</th></tr>"
            + "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>"
                      for k, v in reference.items())
            + "</table>"
            f"<img src=\"crops/{html.escape(crop.name)}\" alt=\"{html.escape(r.sample_id)}\">"
            "</div>"
            "</section>"
        )

    css = """
<style>
body { font-family: Arial, sans-serif; margin: 24px; }
section { border: 1px solid #ccc; padding: 12px; margin-bottom: 20px; }
.grid { display: grid; grid-template-columns: 280px 220px 1fr; gap: 16px; align-items: start; }
table { border-collapse: collapse; }
th, td { border: 1px solid #ddd; padding: 6px; vertical-align: top; }
img { max-width: 100%; border: 1px solid #999; }
</style>
"""
    out_path = ANN / "accuracy_review.html"
    out_path.write_text(
        "<!doctype html><html><head><meta charset=\"utf-8\">" + css +
        "</head><body><h1>Dòng mẫu - đối chiếu CSV/PDF</h1>" +
        "".join(cards) + "</body></html>",
        encoding="utf-8",
    )
    print(f"Đã ghi {out_path} với {len(cards)} dòng mẫu")
    print(f"Crops: {crop_dir}")


# ----------------------------------------------------------------------- report
def cmd_report(a):
    c = pd.read_csv(ANN / "accuracy_compare.csv", dtype=str, keep_default_na=False)
    d = read_adjudicate(ANN / "accuracy_adjudicate.csv")
    bad = d[~d["verdict"].str.strip().str.lower().isin(("",) + VERDICTS)]
    if len(bad):
        sys.exit("Cột verdict có giá trị lạ (chỉ nhận: " + ", ".join(VERDICTS) + "):\n"
                 + bad[["sample_id", "field", "verdict"]].head(10).to_string())
    bad_source = d[~d["error_source"].str.strip().str.lower().isin(("",) + ERROR_SOURCES)]
    if len(bad_source):
        sys.exit("Cột error_source có giá trị lạ (chỉ nhận: " + ", ".join(ERROR_SOURCES) + "):\n"
                 + bad_source[["sample_id", "field", "error_source"]].head(10).to_string())
    verdict = {(r.sample_id, r.field): r.verdict.strip().lower() for r in d.itertuples()}

    def judge(r, field):
        if r.found == "0":
            if field != "page":
                return "untestable"
            v = verdict.get((r.sample_id, "row"), "")
            return "error" if v == "pipeline_sai" else ("unresolved" if v in ("", "khong_ro") else "untestable")
        ok = {"page": r.page_ok == "1", "date": r.date_ok == "1", "amount": r.amount_ok == "1",
              "details": r.details_status == "ok"}[field]
        if ok:
            return "correct"
        v = verdict.get((r.sample_id, field), "")
        if v == "pipeline_sai":
            return "error"
        return "correct" if v in ("tham_chieu_sai", "tuong_duong") else "unresolved"

    lines = []
    out = lines.append
    out("KIỂM CHỨNG ĐỘ CHÍNH XÁC TRÍCH XUẤT (VCB 13/09 + 14/09)")
    out("Sai = pipeline_sai đã xác nhận. Cận trên coi mọi mục chưa xác nhận hoặc khong_ro là sai.")
    out(f"Khoảng tin cậy: Wilson 95%. Tổng dòng mẫu: {len(c)}\n")
    for typ in ["random"] + sorted(set(c["sample_type"]) - {"random"}):
        sub = c[c["sample_type"] == typ]
        if sub.empty:
            continue
        head = "MẪU NGẪU NHIÊN ĐƠN GIẢN (tỷ lệ lỗi chính)" if typ == "random" \
            else f"MẪU CÓ CHỦ ĐÍCH '{typ}' (chỉ để tìm kiểu lỗi, KHÔNG dùng làm tỷ lệ chung)"
        out(f"=== {head}: {len(sub)} dòng ===")
        out(f"{'trường':9s}{'n':>6s}{'sai':>6s}{'chưa rõ':>9s}{'tỷ lệ sai':>11s}{'Wilson 95%':>22s}{'cận trên':>10s}")
        row_err = row_n = 0
        for f in FIELDS:
            res = [judge(r, f) for r in sub.itertuples()]
            n = sum(x != "untestable" for x in res)
            e, u = res.count("error"), res.count("unresolved")
            lo, hi = wilson(e, n)
            _, hi_up = wilson(e + u, n)
            rate = f"{e / n:.2%}" if n else "-"
            out(f"{f:9s}{n:>6d}{e:>6d}{u:>9d}{rate:>11s}{f'[{lo:.2%}, {hi:.2%}]':>22s}{hi_up:>10.2%}")
        for r in sub.itertuples():
            rs = [judge(r, f) for f in FIELDS]
            if any(x != "untestable" for x in rs):
                row_n += 1
                row_err += any(x == "error" for x in rs)
        lo, hi = wilson(row_err, row_n)
        out(f"{'cả dòng':9s}{row_n:>6d}{row_err:>6d}{'':>9s}"
            f"{(row_err / row_n if row_n else float('nan')):>11.2%}{f'[{lo:.2%}, {hi:.2%}]':>22s}")
        out("")

    out("=== KIỂU LỖI ĐÃ XÁC NHẬN (verdict = pipeline_sai) ===")
    conf = d[d["verdict"].str.strip().str.lower() == "pipeline_sai"]
    if conf.empty:
        out("(chưa có)")
    else:
        t = conf.assign(error_type=conf["error_type"].replace("", "chua_phan_loai"))
        t = t.assign(error_source=t["error_source"].replace("", "khong_ro"))
        out(t.groupby(["field", "error_type", "error_source", "sample_type"]).size().rename("so_dong").to_string())
        out("\nVí dụ (đã bỏ nội dung, chỉ in STT/trang để bạn tra lại):")
        for r in conf.head(15).itertuples():
            out(f"  {r.sample_id} ngày {r.day} STT {r.STT} trang {r.PageId} | {r.field} | {r.error_type or '?'}")
    n_pending = int((d["verdict"].str.strip() == "").sum())
    out(f"\nMục chưa điền verdict: {n_pending}/{len(d)}")
    text = "\n".join(lines)
    REP.mkdir(parents=True, exist_ok=True)
    (REP / "accuracy_summary.txt").write_text(text, encoding="utf-8")
    print(text)
    print(f"\nĐã lưu {REP / 'accuracy_summary.txt'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest").set_defaults(fn=cmd_selftest)
    p = sub.add_parser("sample")
    p.add_argument("--n-random", type=int, default=300)
    p.add_argument("--per-stratum", type=int, default=12, help="số dòng mỗi ô (ngày x kênh)")
    p.add_argument("--n-top", type=int, default=30, help="số dòng có số tiền lớn nhất")
    p.add_argument("--n-boundary", type=int, default=40, help="số dòng đầu/cuối trang")
    p.set_defaults(fn=cmd_sample)
    sub.add_parser("compare").set_defaults(fn=cmd_compare)
    sub.add_parser("review").set_defaults(fn=cmd_review)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()