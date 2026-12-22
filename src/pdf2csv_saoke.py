#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Chuyển PDF sao kê (Vietcombank - MTTQ) sang CSV cùng schema với dữ liệu hiện có:

PageId,Date,Time,DocumentNumber,ReferenceNumber,TransactionDetails,
DebitAmount,CreditAmount,Balance,OffsetAccount

Cài đặt:   pip install pdfplumber

BƯỚC 1 - xem PDF có đọc được không và cột được nhận diện ra sao:
    python pdf2csv_saoke.py inspect file.pdf --page 1

BƯỚC 2 - thử trên vài trang:
    python src/pdf2csv_saoke.py convert file.pdf --pages 1-30 --outdir archive/out_test

BƯỚC 3 - chạy toàn bộ:
    python src/pdf2csv_saoke.py convert file.pdf --outdir data/interim/extracted \
        --prefix Vietcombank-0011001932418-20240913-20240914 \
        --date-range 13/09/2024-14/09/2024 --workers 6

Đã hỗ trợ sẵn mẫu sao kê MTTQ 4 cột: STT | NGÀY GIAO DỊCH | SỐ TIỀN | DIỄN GIẢI
(SỐ TIỀN được coi là tiền vào = CreditAmount; STT dùng để kiểm tra thiếu/nhảy dòng).

CHECKPOINT / CHẠY TIẾP:
- Mỗi chunk (mặc định 25 trang) xong là được lưu ngay vào <outdir>/.ckpt_<prefix>/.
  Nếu bị ngắt (Ctrl+C, mất điện, treo máy) chỉ cần chạy LẠI ĐÚNG LỆNH CŨ:
  chunk nào đã có sẽ được bỏ qua, chỉ chạy phần còn thiếu.
- Chạy xong sẽ ghi <prefix>_DONE.json; lần sau gặp file này thì bỏ qua cả PDF.
- Đổi PDF / --chunk / --colmap / --pages mà checkpoint cũ không khớp: script sẽ dừng
  và báo; dùng --restart để xóa checkpoint làm lại từ đầu.
- --force: bỏ qua DONE nhưng vẫn dùng checkpoint (chỉ ghép lại CSV, rất nhanh;
  dùng khi đổi --rows-per-file hoặc --date-range).
- --clean-ckpt: xóa checkpoint sau khi hoàn tất (mặc định giữ lại).

Nếu không tự nhận diện được tiêu đề cột, chỉ định tay (chỉ số cột tính từ 0):
    --colmap "STT=0,datetime=1,CreditAmount=2,TransactionDetails=3"
Các khóa hợp lệ: STT, datetime, time, DocumentNumber, ReferenceNumber,
TransactionDetails, DebitAmount, CreditAmount, Balance, OffsetAccount
"""
import argparse
import csv
import json
import os
import re
import shutil
import sys
import time
import unicodedata
from collections import Counter
from datetime import datetime
from multiprocessing import Pool
from pathlib import Path

import pdfplumber

# Windows console thường dùng cp1252 và không thể in đầy đủ tiếng Việt.
# Ép stdout/stderr sang UTF-8 để tránh UnicodeEncodeError.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

COLUMNS = ["PageId", "STT", "Date", "Time", "DocumentNumber", "ReferenceNumber",
           "TransactionDetails", "DebitAmount", "CreditAmount", "Balance",
           "OffsetAccount"]
DUP_KEYS = [k for k in COLUMNS if k not in ("PageId", "STT")]
VALID_KEYS = {"STT", "datetime", "time", "DocumentNumber", "ReferenceNumber",
              "TransactionDetails", "DebitAmount", "CreditAmount", "Balance",
              "OffsetAccount"}

DATE_RX = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
TIME_RX = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})")

# Thứ tự quan trọng: khớp quy tắc đầu tiên thỏa mãn
HEADER_RULES = [
    ("STT", r"^stt$|^so tt$|^no\.?$"),
    ("DebitAmount", r"ghi no|debit"),
    ("CreditAmount", r"ghi co|credit|^co$|^so tien$|^amount$"),
    ("Balance", r"so du|balance"),
    ("ReferenceNumber", r"tham chieu|reference|\bref\b"),
    ("OffsetAccount", r"so tai khoan|offset account"),
    ("DocumentNumber", r"so ct|chung tu|document|doc\.? ?no"),
    ("TransactionDetails", r"noi dung|mo ta giao dich|transaction comment|detail|description|dien giai"),
    ("datetime", r"thoi gian|ngay|date"),
    ("time", r"\bgio\b|\btime\b"),
]

FOOTER_RX = re.compile(r"tong cong|^total|so du dau|so du cuoi|opening|closing|"
                       r"^(trang|page)\s*\d+")

# Bảng có đường kẻ (mẫu MTTQ).
LINES_SETTINGS = {"vertical_strategy": "lines", "horizontal_strategy": "lines"}

# Chữ trong ô được tự ghép từ vị trí từng từ (không dùng text của extract_tables,
# vì bản pdfplumber cũ có thể làm dính chữ: "Van hoaTP.HCM").
# Khoảng cách ngang < WORD_X_TOL thì coi là cùng một từ. Nếu thấy chữ bị tách
# thừa khoảng trắng thì tăng lên 2; nếu vẫn dính chữ thì giảm xuống 1.
WORD_X_TOL = 1.5

TEXT_SETTINGS = {"vertical_strategy": "text", "horizontal_strategy": "text",
                 "snap_tolerance": 3, "join_tolerance": 3,
                 "intersection_tolerance": 5}


# ----------------------------------------------------------------- tiện ích
def norm(s):
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.replace("đ", "d").replace("Đ", "D").lower()
    return re.sub(r"\s+", " ", s).strip()


def clean(s):
    """Giữ ngắt dòng (như dữ liệu hiện có), bỏ khoảng trắng thừa."""
    if s is None:
        return ""
    s = unicodedata.normalize("NFC", str(s)).replace("\r", "")
    lines = [ln.strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def parse_amount(s):
    if s is None:
        return None
    t = re.sub(r"[^\d.,]", "", str(s))
    if not re.search(r"\d", t):
        return None
    t = re.sub(r"[.,]\d{2}$", "", t)          # bỏ phần thập phân ",00" / ".00"
    digits = re.sub(r"\D", "", t)
    return int(digits) if digits else None


def fmt_amount(n, raw):
    if n is not None:
        return f"{n:,}"
    return raw or ""


def detect_header(row):
    m = {}
    for i, cell in enumerate(row):
        t = norm(cell or "")
        if not t or len(t) > 40:      # ô tiêu đề thì ngắn; bỏ ô nội dung dài
            continue
        for field, rx in HEADER_RULES:
            if field not in m and re.search(rx, t):
                m[field] = i
                break
    return m if len(m) >= 3 else None


def parse_colmap(s):
    m = {}
    for part in s.split(","):
        k, v = part.split("=")
        k = k.strip()
        if k not in VALID_KEYS:
            sys.exit(f"Khóa không hợp lệ trong --colmap: {k}")
        m[k] = int(v)
    return m


def parse_range(s, n_pages):
    if not s or s == "all":
        return 1, n_pages
    a, b = s.split("-")
    return max(1, int(a)), min(n_pages, int(b))


# ----------------------------------------------------------- trích xuất bảng
def table_rows(page, settings):
    """Như page.extract_tables nhưng ghép chữ trong ô theo vị trí từng từ."""
    words = page.extract_words(x_tolerance=WORD_X_TOL, y_tolerance=3,
                               keep_blank_chars=False)
    out = []
    for t in page.find_tables(settings):
        for row in t.rows:
            boxes = list(row.cells)
            real = [b for b in boxes if b]
            if not real:
                continue
            r_top = min(b[1] for b in real)
            r_bot = max(b[3] for b in real)
            rw = [w for w in words
                  if r_top <= (w["top"] + w["bottom"]) / 2 <= r_bot]
            cells = []
            for b in boxes:
                if not b:
                    cells.append("")
                    continue
                x0, top, x1, bot = b
                ws = [w for w in rw
                      if x0 <= (w["x0"] + w["x1"]) / 2 <= x1
                      and top <= (w["top"] + w["bottom"]) / 2 <= bot]
                ws.sort(key=lambda w: (round(w["top"]), w["x0"]))
                lines, cur, cur_top = [], [], None
                for w in ws:
                    if cur_top is None or abs(w["top"] - cur_top) <= 2:
                        cur.append(w["text"])
                        cur_top = w["top"] if cur_top is None else cur_top
                    else:
                        lines.append(" ".join(cur))
                        cur, cur_top = [w["text"]], w["top"]
                if cur:
                    lines.append(" ".join(cur))
                cells.append("\n".join(lines))
            out.append(cells)
    return out


def extract_rows(page):
    """Thử bảng có đường kẻ trước, rồi đến bảng theo vị trí chữ."""
    for settings in (LINES_SETTINGS, TEXT_SETTINGS):
        try:
            if settings is LINES_SETTINGS:
                rows = table_rows(page, settings)
            else:
                rows = [r for t in page.extract_tables(settings) for r in t]
        except Exception:
            rows = []
        rows = [r for r in rows if r and len(r) >= 3]
        if any(DATE_RX.search(c or "") for r in rows for c in r):
            return rows
    return []


TEXT_STT_RX = re.compile(
    r"(?m)^\s*(?P<stt>\d+)\s+"
    r"(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+"
    r"(?P<time>\d{1,2}:\d{2}:\d{2})"
    r"(?P<rest>.*)$"
)


def extract_text_stt_rows(page, page_no):
    """Fallback cho bảng VCB mà pdfplumber gom nhiều giao dịch vào một ô."""
    text = page.extract_text() or ""
    matches = list(TEXT_STT_RX.finditer(text))
    rows = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        continuation = text[start:end].strip()
        rest = (m.group("rest").strip() + ("\n" + continuation if continuation else "")).strip()

        amounts = re.findall(r"\d[\d.]*,\d{2}", rest)
        debit = credit = ""
        if len(amounts) >= 2:
            debit = amounts[0].replace(".", "").replace(",", ".")
            credit = amounts[1].replace(".", "").replace(",", ".")
        elif len(amounts) == 1:
            credit = amounts[0].replace(".", "").replace(",", ".")

        rows.append({
            "PageId": page_no,
            "Date": m.group("date"),
            "Time": m.group("time"),
            "DocumentNumber": "",
            "ReferenceNumber": "",
            "TransactionDetails": rest,
            "STT": m.group("stt"),
            "DebitAmount": debit,
            "CreditAmount": credit,
            "Balance": "",
            "OffsetAccount": "",
            "_cont": False,
        })
    return rows


def build_row(cells, m, page_no):
    def g(f):
        if f in m and m[f] < len(cells) and cells[m[f]]:
            return clean(cells[m[f]])
        return ""

    dt = g("datetime")
    dm = DATE_RX.search(dt)
    details = g("TransactionDetails")
    if details.startswith('"'):          # PDF bọc nội dung trong "..."
        details = details[1:]
    if details.endswith('"'):
        details = details[:-1]
    details = details.strip()
    tm = TIME_RX.search(dt) or TIME_RX.search(g("time"))
    date = f"{int(dm.group(1)):02d}/{int(dm.group(2)):02d}/{dm.group(3)}" if dm else ""
    time_ = f"{int(tm.group(1)):02d}:{tm.group(2)}:{tm.group(3)}" if tm else ""
    rec = {
        "PageId": page_no, "Date": date, "Time": time_,
        "DocumentNumber": g("DocumentNumber"),
        "ReferenceNumber": g("ReferenceNumber"),
        "TransactionDetails": details,
        "STT": g("STT"),
        "DebitAmount": g("DebitAmount"), "CreditAmount": g("CreditAmount"),
        "Balance": g("Balance"), "OffsetAccount": g("OffsetAccount"),
    }
    has_amount = bool(rec["DebitAmount"] or rec["CreditAmount"])
    if "STT" in m and rec["STT"]:
        has_amount = has_amount or rec["STT"].isdigit()
    # dòng không có ngày và không có số tiền = phần nối tiếp của dòng trước
    rec["_cont"] = (not date) and (not has_amount)
    return rec


def worker(job):
    """Trả về (k, kết_quả, lỗi). Có lỗi ở trang nào thì chunk KHÔNG được lưu
    checkpoint, lần chạy sau sẽ làm lại đúng chunk đó."""
    k, path, pages, gmap = job
    out, errors = [], []
    try:
        pdf = pdfplumber.open(path)
    except Exception as e:
        return k, [], [f"không mở được PDF: {type(e).__name__}: {e}"]
    with pdf:
        for pn in pages:
            try:
                page = pdf.pages[pn - 1]
                m = gmap
                recs = []
                table_cells = extract_rows(page)
                text_recs = extract_text_stt_rows(page, pn)
                if len(text_recs) > len(table_cells):
                    recs = text_recs
                else:
                    for cells in table_cells:
                        cells = [c if c is not None else "" for c in cells]
                        h = detect_header(cells)
                        if h:
                            m.update(h)
                            continue
                        if not any(clean(c) for c in cells):
                            continue
                        rec = build_row(cells, m, pn)
                        if rec["_cont"]:
                            joined = norm(" ".join(clean(c) for c in cells))
                            if len(joined) < 80 and FOOTER_RX.search(joined):
                                continue
                        recs.append(rec)
                out.append((pn, recs))
            except Exception as e:
                errors.append(f"trang {pn}: {type(e).__name__}: {e}")
            try:
                page.flush_cache()
            except Exception:
                pass
    return k, out, errors


# ------------------------------------------------------------ checkpoint
def atomic_write(path, write_fn, mode="w", **kw):
    """Ghi ra file .tmp rồi đổi tên: bị ngắt giữa chừng không để lại file hỏng."""
    tmp = Path(str(path) + ".tmp")
    with open(tmp, mode, **kw) as fh:
        write_fn(fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def save_chunk(ckdir, k, pages, result):
    payload = {"k": k, "pages": pages, "result": result}
    atomic_write(ckdir / f"chunk_{k:05d}.json",
                 lambda fh: json.dump(payload, fh, ensure_ascii=False),
                 encoding="utf-8")


def load_chunk(ckdir, k, pages):
    """Đọc checkpoint; trả None nếu thiếu/hỏng/không khớp (sẽ chạy lại chunk đó)."""
    fp = ckdir / f"chunk_{k:05d}.json"
    if not fp.exists():
        return None
    try:
        with open(fp, encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("k") == k and d.get("pages") == pages:
            return d["result"]
    except Exception:
        pass
    return None


def prepare_ckdir(ckdir, manifest, restart):
    """Tạo thư mục checkpoint; dừng nếu checkpoint cũ không khớp tham số hiện tại."""
    mf = ckdir / "manifest.json"
    if restart and ckdir.exists():
        shutil.rmtree(ckdir)
        print("Đã xóa checkpoint cũ (--restart).")
    if ckdir.exists() and mf.exists():
        try:
            old = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            old = None
        if old != manifest:
            sys.exit("Checkpoint cũ KHÔNG khớp (PDF/--chunk/--colmap/--pages đã đổi).\n"
                     f"  cũ : {old}\n  mới: {manifest}\n"
                     "Dùng --restart để xóa checkpoint và chạy lại từ đầu.")
    ckdir.mkdir(parents=True, exist_ok=True)
    atomic_write(mf, lambda fh: json.dump(manifest, fh, ensure_ascii=False, indent=1),
                 encoding="utf-8")


def find_global_map(path, pages):
    with pdfplumber.open(path) as pdf:
        for pn in pages[:10]:
            for r in extract_rows(pdf.pages[pn - 1]):
                h = detect_header([c or "" for c in r])
                if h:
                    return h
    return None


# ----------------------------------------------------------------- kiểm tra
def to_ts(r):
    if not r["Date"]:
        return None
    try:
        return datetime.strptime(f"{r['Date']} {r['Time'] or '00:00:00'}",
                                 "%d/%m/%Y %H:%M:%S")
    except ValueError:
        return None


def balance_check(recs, flags):
    idx = [i for i, r in enumerate(recs) if r["_b"] is not None]
    if len(idx) < 10:
        return None

    def delta(r):
        return (r["_c"] or 0) - (r["_d"] or 0)

    asc = desc = 0
    for a, b in zip(idx[:2000], idx[1:2001]):
        ra, rb = recs[a], recs[b]
        asc += (rb["_b"] - ra["_b"] == delta(rb))
        desc += (ra["_b"] - rb["_b"] == delta(ra))
    order = "asc" if asc >= desc else "desc"
    breaks = 0
    for a, b in zip(idx, idx[1:]):
        ra, rb = recs[a], recs[b]
        if order == "asc":
            ok, bad = rb["_b"] - ra["_b"] == delta(rb), b
        else:
            ok, bad = ra["_b"] - rb["_b"] == delta(ra), a
        if not ok:
            flags[bad].append("balance_break")
            breaks += 1
    return order, len(idx) - 1, breaks


def compute_flags(recs, gmap, date_range):
    flags = [[] for _ in recs]
    lo = hi = None
    if date_range:
        a, b = date_range.split("-")
        lo = datetime.strptime(a, "%d/%m/%Y")
        hi = datetime.strptime(b, "%d/%m/%Y").replace(hour=23, minute=59, second=59)
    tss = [to_ts(r) for r in recs]
    valid = [t for t in tss if t]
    direction = 1 if (not valid or valid[-1] >= valid[0]) else -1
    prev_ts = None
    prev_stt = None
    seen_full = Counter()
    for i, r in enumerate(recs):
        f = flags[i]
        c, d = r["_c"], r["_d"]
        if c is None and d is None:
            f.append("no_amount")
        if c is not None and d is not None:
            f.append("both_amount")
        if (c is not None and c <= 0) or (d is not None and d <= 0):
            f.append("neg_or_zero")
        if r["_bad_number"]:
            f.append("bad_number")
        if "STT" in gmap:
            s_ = r["_stt"]
            if s_ is None:
                f.append("no_stt")
            else:
                if prev_stt is not None and s_ != prev_stt + 1:
                    f.append("stt_gap")
                prev_stt = s_
        t = tss[i]
        if t is None:
            f.append("bad_date")
        else:
            if lo and not (lo <= t <= hi):
                f.append("date_outside_range")
            if prev_ts and (t - prev_ts).total_seconds() * direction < 0:
                f.append("date_backwards")
            prev_ts = t
        if i and r["PageId"] < recs[i - 1]["PageId"]:
            f.append("page_backwards")
        if len(re.sub(r"\s", "", r["TransactionDetails"])) < 8:
            f.append("short_text")
        if "ReferenceNumber" in gmap and not r["ReferenceNumber"]:
            f.append("no_ref")
        key = tuple(r[k] for k in DUP_KEYS)
        if i and key == tuple(recs[i - 1][k] for k in DUP_KEYS) \
                and r["PageId"] != recs[i - 1]["PageId"]:
            f.append("dup_across_pagebreak")
        seen_full[key] += 1
        if seen_full[key] > 1:
            f.append("dup_full_row(thong_tin)")
    bal = balance_check(recs, flags) if "Balance" in gmap else None
    return flags, bal


# ------------------------------------------------------------------- lệnh
def cmd_inspect(a):
    with pdfplumber.open(a.pdf) as pdf:
        print(f"pdfplumber {pdfplumber.__version__}")
        print(f"Tổng số trang: {len(pdf.pages)}")
        page = pdf.pages[a.page - 1]
        print(f"\n=== Trang {a.page}: text thô (800 ký tự đầu) ===")
        print((page.extract_text() or "")[:800])
        for name, st in (("LINES", LINES_SETTINGS), ("TEXT (dự phòng)", TEXT_SETTINGS)):
            try:
                if st is LINES_SETTINGS:
                    rows = table_rows(page, st)
                else:
                    rows = [r for t in page.extract_tables(st) for r in t]
            except Exception as e:
                print(f"\n[{name}] lỗi: {e}")
                continue
            print(f"\n=== [{name}] {len(rows)} dòng ===")
            for r in rows[:8]:
                print([clean(c) for c in r])
            if rows and name == "LINES":
                print(f"... (còn {max(0, len(rows) - 8)} dòng nữa)")
            for r in rows:
                h = detect_header([c or "" for c in r])
                if h:
                    print("Nhận diện tiêu đề ->", h)
                    break


def cmd_convert(a):
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    prefix = a.prefix or Path(a.pdf).stem
    done_path = outdir / f"{prefix}_DONE.json"
    ckdir = outdir / f".ckpt_{prefix}"

    # --- Checkpoint mức file: đã xong thì bỏ qua cả PDF
    if done_path.exists() and not (a.force or a.restart):
        info = json.loads(done_path.read_text(encoding="utf-8"))
        print(f"[BỎ QUA] {prefix}: đã hoàn tất ({info.get('n_rows', '?'):,} dòng, "
              f"{info.get('n_files', '?')} file). Dùng --force để ghép lại, "
              f"--restart để làm lại từ đầu.")
        return
    if a.restart and done_path.exists():
        done_path.unlink()

    with pdfplumber.open(a.pdf) as pdf:
        n_pages = len(pdf.pages)
    p0, p1 = parse_range(a.pages, n_pages)
    pages = list(range(p0, p1 + 1))
    gmap = parse_colmap(a.colmap) if a.colmap else find_global_map(a.pdf, pages)
    if not gmap:
        sys.exit("Không nhận diện được tiêu đề cột. Chạy 'inspect' rồi dùng --colmap.")
    print(f"PDF {n_pages} trang, xử lý {p0}-{p1}. Ánh xạ cột: {gmap}")

    manifest = {"pdf_name": Path(a.pdf).name, "pdf_size": os.path.getsize(a.pdf),
                "n_pages": n_pages, "pages": [p0, p1], "chunk": a.chunk,
                "gmap": gmap, "word_x_tol": WORD_X_TOL}
    prepare_ckdir(ckdir, manifest, a.restart)

    chunks = [pages[i:i + a.chunk] for i in range(0, len(pages), a.chunk)]
    results = {}                       # k -> kết quả của chunk
    for k, pg in enumerate(chunks):
        r = load_chunk(ckdir, k, pg)
        if r is not None:
            results[k] = r
    pending = [(k, a.pdf, chunks[k], gmap) for k in range(len(chunks)) if k not in results]
    print(f"Chunk: {len(chunks)} | đã có checkpoint: {len(results)} | cần chạy: {len(pending)}")

    failed = {}                        # k -> danh sách lỗi
    t0, n_done = time.time(), 0

    def handle(res):
        nonlocal n_done
        k, out, errs = res
        n_done += 1
        if errs:
            failed[k] = errs
        else:
            save_chunk(ckdir, k, chunks[k], out)      # lưu NGAY khi xong chunk
            results[k] = json.loads(json.dumps(out))  # cùng dạng với khi nạp lại từ file
        el = time.time() - t0
        eta = el / n_done * (len(pending) - n_done)
        print(f"  [{n_done}/{len(pending)}] chunk {k} xong | đã chạy {el/60:.1f} phút | "
              f"còn ~{eta/60:.1f} phút" + (f" | LỖI {len(errs)}" if errs else ""),
              flush=True)

    if pending:
        try:
            if a.workers > 1:
                with Pool(a.workers) as pool:
                    for res in pool.imap_unordered(worker, pending):
                        handle(res)
            else:
                for j in pending:
                    handle(worker(j))
        except KeyboardInterrupt:
            print(f"\nBị ngắt. Đã lưu {len(results)}/{len(chunks)} chunk. "
                  "Chạy lại đúng lệnh cũ để tiếp tục.")
            sys.exit(130)
    print()

    if failed:
        print(f"CÒN {len(failed)} chunk lỗi (chưa lưu checkpoint, chưa ghi CSV):")
        for k in sorted(failed)[:10]:
            print(f"  chunk {k} (trang {chunks[k][0]}-{chunks[k][-1]}): {failed[k][:3]}")
        sys.exit("Chạy lại đúng lệnh cũ để thử lại các chunk lỗi.")

    results = [results[k] for k in range(len(chunks))]

    recs, pages_with_rows, orphans = [], set(), 0
    for res in results:
        for pn, page_recs in res:
            if page_recs:
                pages_with_rows.add(pn)
            for r in page_recs:
                if r["_cont"]:
                    if recs:
                        prev = recs[-1]
                        if r["TransactionDetails"]:
                            prev["TransactionDetails"] = (
                                prev["TransactionDetails"] + "\n" + r["TransactionDetails"]).strip()
                        for f in ("DebitAmount", "CreditAmount", "Balance", "OffsetAccount",
                                  "ReferenceNumber", "DocumentNumber"):
                            if not prev[f] and r[f]:
                                prev[f] = r[f]
                    else:
                        orphans += 1
                else:
                    recs.append(r)

    for r in recs:
        r["_d"] = parse_amount(r["DebitAmount"])
        r["_c"] = parse_amount(r["CreditAmount"])
        r["_b"] = parse_amount(r["Balance"])
        for field, value_key in (("DebitAmount", "_d"), ("CreditAmount", "_c")):
            if r[value_key] == 0:
                r[value_key] = None
                r[field] = ""
        r["_stt"] = int(r["STT"]) if r.get("STT", "").isdigit() else None
        r["_bad_number"] = any(r[k] and parse_amount(r[k]) is None
                               for k in ("DebitAmount", "CreditAmount", "Balance"))
        r["DebitAmount"] = fmt_amount(r["_d"], r["DebitAmount"])
        r["CreditAmount"] = fmt_amount(r["_c"], r["CreditAmount"])
        r["Balance"] = fmt_amount(r["_b"], r["Balance"])

    flags, bal = compute_flags(recs, gmap, a.date_range)

    # Xóa _parsed_ cũ (có thể thừa nếu lần trước chia nhiều file hơn lần này)
    for old in outdir.glob(f"{prefix}_parsed_*.csv"):
        old.unlink()
    files = []
    for k, start in enumerate(range(0, len(recs), a.rows_per_file), 1):
        chunk = recs[start:start + a.rows_per_file]
        fp = outdir / f"{prefix}_parsed_{k:03d}.csv"

        def _w(fh, chunk=chunk):
            w = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore",
                               lineterminator="\n")
            w.writeheader()
            w.writerows(chunk)
        atomic_write(fp, _w, newline="", encoding="utf-8")
        files.append((fp, start, chunk))

    flag_path = outdir / f"{prefix}_flagged.csv"
    flag_counter = Counter()

    def _wf(fh):
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["row_index", "PageId", "STT", "Date", "Time", "DebitAmount",
                    "CreditAmount", "flags", "TransactionDetails"])
        for i, (r, f) in enumerate(zip(recs, flags)):
            for x in f:
                flag_counter[x] += 1
            if f:
                w.writerow([i, r["PageId"], r["STT"], r["Date"], r["Time"],
                            r["DebitAmount"], r["CreditAmount"], "|".join(f),
                            r["TransactionDetails"].replace("\n", " ")[:100]])
    atomic_write(flag_path, _wf, newline="", encoding="utf-8")

    # Đánh dấu hoàn tất (checkpoint mức file) - ghi SAU CÙNG
    done = {"n_rows": len(recs), "n_files": len(files), "n_pages": n_pages,
            "pages": [p0, p1], "finished": datetime.now().isoformat(timespec="seconds"),
            "flags": dict(flag_counter)}
    atomic_write(done_path, lambda fh: json.dump(done, fh, ensure_ascii=False, indent=1),
                 encoding="utf-8")
    if a.clean_ckpt:
        shutil.rmtree(ckdir, ignore_errors=True)

    # ---------------------------------------------------------------- báo cáo
    tot_c = sum(r["_c"] or 0 for r in recs)
    tot_d = sum(r["_d"] or 0 for r in recs)
    dates = sorted({t for t in (to_ts(r) for r in recs) if t})
    print("=== TỔNG QUAN ===")
    print(f"Số file: {len(files)} | tổng dòng: {len(recs):,} | "
          f"tổng thu: {tot_c:,} VND | tổng chi: {tot_d:,} VND")
    if dates:
        print(f"Ngày: {dates[0]:%Y-%m-%d} -> {dates[-1]:%Y-%m-%d}")
    print("\n=== MỖI FILE ===")
    for fp, start, chunk in files:
        pg = [r["PageId"] for r in chunk]
        present = len(set(pg))
        expected = max(pg) - min(pg) + 1
        sc = sum(r["_c"] or 0 for r in chunk)
        print(f"{fp.name}: {len(chunk):,} dòng | trang {min(pg)}-{max(pg)} "
              f"({present}/{expected}) | thu {sc:,}")
    print("\n=== SỐ DÒNG BỊ CỜ THEO LOẠI ===")
    for k, v in sorted(flag_counter.items()):
        print(f"{k:28s}{v}")
    if bal:
        order, n, br = bal
        print(f"\nĐối chiếu số dư: thứ tự {order}, kiểm tra được {n:,} cặp, gãy {br}")
    elif "Balance" not in gmap:
        print("\nPDF không có cột số dư -> không đối chiếu số dư được.")
    missing = [p for p in pages if p not in pages_with_rows]
    print(f"Trang không trích được dòng nào: {len(missing)} {missing[:20]}"
          f"{' ...' if len(missing) > 20 else ''}")
    if orphans:
        print(f"Dòng nối tiếp mồ côi (không có dòng trước): {orphans}")
    print(f"\nFile cờ để kiểm tra tay với PDF: {flag_path}")
    print("Lưu ý: so tổng thu và số dòng ở trên với dòng tổng cuối PDF (nếu có).")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("pdf")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(fn=cmd_inspect)
    p = sub.add_parser("convert")
    p.add_argument("pdf")
    p.add_argument("--outdir", default="data/interim/extracted",
                   help="thư mục lưu CSV trích xuất và checkpoint")
    p.add_argument("--prefix", default=None)
    p.add_argument("--pages", default="all", help="vd: 1-50")
    p.add_argument("--colmap", default=None)
    p.add_argument("--date-range", default=None, help="vd: 13/09/2024-14/09/2024")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--chunk", type=int, default=25, help="số trang mỗi tác vụ")
    p.add_argument("--rows-per-file", type=int, default=10000)
    p.add_argument("--restart", action="store_true",
                   help="xóa checkpoint + DONE, chạy lại từ đầu")
    p.add_argument("--force", action="store_true",
                   help="bỏ qua DONE, ghép lại CSV từ checkpoint (không chạy lại PDF)")
    p.add_argument("--clean-ckpt", action="store_true",
                   help="xóa checkpoint sau khi hoàn tất (mặc định giữ lại)")
    p.set_defaults(fn=cmd_convert)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()