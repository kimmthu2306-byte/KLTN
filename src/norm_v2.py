"""Chuẩn hóa nội dung chuyển khoản, phiên bản 2.
Khác bản 03 ở ba điểm: (1) đổi dấu chấm thành khoảng trắng TRƯỚC khi bỏ token chứa chữ số, nên không còn
mất từ đầu của lời nhắn (MBVCB.123456.Cua it long -> giữ 'cua it long'); (2) bỏ câu mẫu BÊN NHẬN
(CT tu <tên> toi ... Mat tran To quoc ... Ban cuu tro TW), giữ lại <tên> là bên gửi; (3) bỏ tiền tố kênh.
Dùng:
  from norm_v2 import normalize_v2
  normalize_v2(raw, keep_case=True)  # loại nhiễu nhưng giữ dấu và kiểu chữ của từ còn lại
  python norm_v2.py --selftest
  python src/prepare_hand_eval_keepcase.py
  python norm_v2.py build --input RAW.csv --text-col raw_text --out data/labeling/to_label_v2.csv \
                          --map-out data/labeling/id_map_v1_v2.csv
Lưu ý: --input phải là văn bản GỐC (chưa qua bản 03). Bản 03 đã bỏ token có chữ số nên không phục hồi được.
Script không bao giờ ghi đè file đã có; hãy dùng tên mới (hậu tố _v2)."""
import argparse
import hashlib
import os
import re
import sys
import unicodedata

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def strip_accents(s):
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


RECIPIENT = r"(?:uy ban trung uong\s+)?mat tran to quoc(?:\s+viet nam|\s+vn)?(?:\s*-?\s*ban cuu tro\s*(?:tw|trung uong)?)?"
CT_FROM_TO = re.compile(r"\bct tu\b\s*(.*?)\s*\btoi\b\s*" + RECIPIENT)
RECIPIENT_ONLY = re.compile(r"\b" + RECIPIENT)
DIGIT_TOKEN = re.compile(r"\S*\d\S*")
CHANNEL = re.compile(r"\b(?:mbvcb|mbbiz|ibvcb|ibft|vietcombank|chuyen khoan(?:chuyen)?|chuyen tien|ck|ct|ft)\b")


def _collapse_whitespace_with_origins(text, origins):
    out, mapped, cursor = [], [], 0
    for match in re.finditer(r"\s+", text):
        out.append(text[cursor:match.start()])
        mapped.extend(origins[cursor:match.start()])
        out.append(" ")
        mapped.append(None)
        cursor = match.end()
    out.append(text[cursor:])
    mapped.extend(origins[cursor:])
    return "".join(out), mapped


def _sub_with_origins(pattern, text, origins, replacement):
    out, mapped, cursor = [], [], 0
    for match in pattern.finditer(text):
        out.append(text[cursor:match.start()])
        mapped.extend(origins[cursor:match.start()])
        if replacement == "capture1":
            out.extend((" ", match.group(1), " "))
            mapped.extend(
                [None]
                + origins[match.start(1):match.end(1)]
                + [None]
            )
        elif replacement == "same_length_spaces":
            out.append(" " * len(match.group(0)))
            mapped.extend([None] * len(match.group(0)))
        else:
            out.append(" ")
            mapped.append(None)
        cursor = match.end()
    out.append(text[cursor:])
    mapped.extend(origins[cursor:])
    return "".join(out), mapped


def _normalize_keep_case(s: str) -> str:
    source = str(s)
    chars, origins = [], []
    for index, char in enumerate(source):
        normalized = " " if char in ('"', ".") else strip_accents(char).lower()
        chars.extend(normalized)
        origins.extend([index] * len(normalized))

    text, origins = _collapse_whitespace_with_origins("".join(chars), origins)
    text, origins = _sub_with_origins(CT_FROM_TO, text, origins, "capture1")
    text, origins = _sub_with_origins(RECIPIENT_ONLY, text, origins, "space")
    text, origins = _sub_with_origins(DIGIT_TOKEN, text, origins, "space")
    text, origins = _sub_with_origins(
        re.compile(r"[^a-z\s]"), text, origins, "same_length_spaces"
    )
    text, origins = _sub_with_origins(CHANNEL, text, origins, "space")
    text, origins = _collapse_whitespace_with_origins(text, origins)
    start = len(text) - len(text.lstrip())
    end = len(text.rstrip())
    origins = origins[start:end]
    text = text[start:end]

    tokens = []
    for match in re.finditer(r"[a-z]+", text):
        source_indexes = [
            index for index in origins[match.start():match.end()]
            if index is not None
        ]
        if not source_indexes:
            continue
        first, last = min(source_indexes), max(source_indexes) + 1
        while last < len(source) and unicodedata.category(source[last]) == "Mn":
            last += 1
        tokens.append(source[first:last])
    return " ".join(tokens)


def normalize_v2(s: str, keep_case: bool = False) -> str:
    if keep_case:
        return _normalize_keep_case(s)

    s = strip_accents(str(s)).lower().replace('"', " ")
    s = re.sub(r"\s+", " ", s.replace(".", " "))
    s = CT_FROM_TO.sub(r" \1 ", s)
    s = RECIPIENT_ONLY.sub(" ", s)
    s = DIGIT_TOKEN.sub(" ", s)
    s = re.sub(r"[^a-z\s]", " ", s)
    s = CHANNEL.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def content_id_v2(norm: str) -> str:
    """ID mới theo nội dung chuẩn hóa v2; tiền tố v2_ để không lẫn với content_id cũ."""
    return "v2_" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def _refuse_overwrite(path):
    if os.path.exists(path):
        sys.exit(f"Từ chối ghi đè file đã có: {path}. Hãy chọn tên mới.")


def build(args):
    import pandas as pd
    for path in (args.out, args.map_out):
        _refuse_overwrite(path)
    df = pd.read_csv(args.input, encoding="utf-8-sig")
    if args.text_col not in df.columns:
        sys.exit(f"Không thấy cột {args.text_col!r}; các cột hiện có: {list(df.columns)}")
    df["text_v2"] = df[args.text_col].map(normalize_v2)
    df["content_id_v2"] = df["text_v2"].map(
        lambda text: content_id_v2(text) if text else "")
    empty = (df["text_v2"] == "").sum()
    # ánh xạ dòng gốc -> id mới (giữ content_id cũ nếu có để truy ngược nhãn cũ)
    keep = [c for c in ("row_id", args.old_id_col, args.text_col, "content_id_v2")
            if c in df.columns]
    df[keep].to_csv(args.map_out, index=False, encoding="utf-8-sig")
    # bảng cần gán nhãn: mỗi nội dung chuẩn hóa một dòng, kèm số lần xuất hiện và một ví dụ gốc
    nonempty = df[df["text_v2"] != ""]
    out = (nonempty.groupby("content_id_v2")
             .agg(text=("text_v2", "first"), n=("text_v2", "size"), raw_example=(args.text_col, "first"))
             .reset_index().rename(columns={"content_id_v2": "content_id"})
             .sort_values("n", ascending=False))
    out.to_csv(args.out, index=False, encoding="utf-8-sig")
    print(f"dòng gốc: {len(df)} | rỗng sau chuẩn hóa (bỏ): {empty} | nội dung duy nhất v2: {len(out)}")
    print(f"đã ghi {args.out} và {args.map_out}")


def selftest():
    tests = [
        ("MBVCB.7029567716.Cua it long nhieu gui den ba con bi thien tai\nak.CT tu toi Uy Ban Trung uong Mat tran To quoc Viet Nam",
         "cua it long nhieu gui den ba con bi thien tai ak"),
        ("MBBIZ6019977369.CTCP PREMIUM THERAPY chuyen tien ung ho\ndong bao thiet hai do con bao so 3",
         "ctcp premium therapy ung ho dong bao thiet hai do con bao so"),
        ("923459.130924.085828.TRAN THI MINH XUAN Chuyen tien ho tro mua lu\nmien Bac",
         "tran thi minh xuan ho tro mua lu mien bac"),
        ("MBVCB.7036288382.Vo chong Ngan Thuy huong ve dong bao Mien\nBac yeu thuong.CT tu LE DINH NGAN toi MAT TRAN TO QUOC VN -\nBAN CUU TRO TW",
         "vo chong ngan thuy huong ve dong bao mien bac yeu thuong le dinh ngan"),
        ("020097040509131834522024ZTC3079901.88785.183443.Vietcombank\nPHAM THI MY LINH chuyen tien",
         "pham thi my linh"),
        ("647547.130924.214519.NGO THI THIEN ung ho ba con vung lu thien tai\nMIEN BAC",
         "ngo thi thien ung ho ba con vung lu thien tai mien bac"),
        # câu mẫu bên nhận không còn tên bên gửi -> rỗng
        ("CT tu toi MAT TRAN TO QUOC VN - BAN CUU TRO TW", ""),
        # tên bên gửi có chữ đ
        ("CT tu Đỗ Văn Đức toi MAT TRAN TO QUOC VN", "do van duc"),
    ]
    bad = 0
    for raw, want in tests:
        got = normalize_v2(raw)
        ok = got == want
        bad += not ok
        print("OK  " if ok else "FAIL", repr(got) if ok else f"{got!r} != {want!r}")
    keep_case_tests = [
        (
            "MBVCB.7029567716.Cua it long nhieu gui den ba con bi thien tai "
            "CT tu toi MAT TRAN TO QUOC VN - BAN CUU TRO TW",
            "Cua it long nhieu gui den ba con bi thien tai",
        ),
        (
            "CT tu Đỗ Văn Đức toi Mặt Trận Tổ Quốc VN",
            "Đỗ Văn Đức",
        ),
        (
            "020097040509131834522024ZTC3079901.88785.183443."
            "NGÔ THỊ THIÊN ủng hộ đồng bào",
            "NGÔ THỊ THIÊN ủng hộ đồng bào",
        ),
    ]
    for raw, want in keep_case_tests:
        got = normalize_v2(raw, keep_case=True)
        ok = got == want
        bad += not ok
        print("OK  " if ok else "FAIL", repr(got) if ok else f"{got!r} != {want!r}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build", help="chuẩn hóa v2, gom trùng, tạo content_id mới và bảng ánh xạ")
    b.add_argument("--input", required=True)
    b.add_argument("--text-col", default="raw_text")
    b.add_argument("--old-id-col", default="content_id")
    b.add_argument("--out", required=True)
    b.add_argument("--map-out", required=True)
    args = ap.parse_args()
    if args.selftest or not args.cmd:
        selftest()
    build(args)