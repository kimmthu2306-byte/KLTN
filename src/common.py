"""Tiện ích dùng chung: nạp vcb_timed.csv, nối với CSV trích xuất để lấy nội dung chuyển khoản."""
import re
import unicodedata
import pandas as pd

STT_CANDS = ["stt"]
TEXT_CANDS = ["diễn giải", "dien giai", "diengiai", "nội dung", "noi dung", "noidung",
              "content", "description", "transactiondetails", "details", "text"]


def strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _pick(df, cands):
    lower = {c.lower().strip(): c for c in df.columns}
    for k in cands:
        if k in lower:
            return lower[k]
    return None


def load_timed(path):
    df = pd.read_csv(path, dtype={"STT": "int64", "day": "int64"}, keep_default_na=False,
                     encoding="utf-8-sig")
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    for c in ("t_exact", "t_est"):
        df[c] = pd.to_datetime(df[c].replace("", pd.NA), errors="coerce")
    return df


def load_extracted(pairs):
    """pairs: ['20240913=path/a.csv', '20240914=path/b.csv'] (một file hoặc nhiều file/ngày: lặp lại khóa)."""
    frames = []
    for p in pairs:
        day, path = p.split("=", 1)
        ext = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        stt = _pick(ext, STT_CANDS)
        txt = _pick(ext, TEXT_CANDS)
        if txt is None:  # dự phòng: cột chuỗi có độ dài trung bình lớn nhất
            txt = max((c for c in ext.columns if c != stt), key=lambda c: ext[c].str.len().mean())
        if stt is None:
            raise SystemExit(f"{path}: không tìm thấy cột STT, các cột là {list(ext.columns)}")
        print(f"[load] {path}: STT='{stt}', nội dung='{txt}', {len(ext):,} dòng")
        frames.append(pd.DataFrame({"day": int(day),
                                    "STT": pd.to_numeric(ext[stt], errors="coerce").astype("Int64"),
                                    "text": ext[txt]}))
    return pd.concat(frames, ignore_index=True)


def load_joined(timed_path, pairs):
    timed = load_timed(timed_path)
    ext = load_extracted(pairs).dropna(subset=["STT"])
    ext["STT"] = ext["STT"].astype("int64")
    dup = ext.duplicated(["day", "STT"]).sum()
    if dup:
        print(f"[cảnh báo] {dup:,} khóa (day, STT) bị lặp trong CSV trích xuất, giữ dòng đầu")
        ext = ext.drop_duplicates(["day", "STT"])
    out = timed.merge(ext, on=["day", "STT"], how="left")
    miss = out["text"].isna().sum()
    print(f"[join] {len(out):,} dòng, {miss:,} dòng không có nội dung" + (" (!)" if miss else ""))
    out["text"] = out["text"].fillna("")
    return out
