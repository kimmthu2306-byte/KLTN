"""Gán nhãn nội dung chuyển khoản bằng LLM chạy cục bộ (Ollama), theo lô, có checkpoint.

Các bước:
  python 06_llm_label.py init                      # tạo data/labeling/labels.json (bộ nhãn + ví dụ), HÃY SỬA TRƯỚC KHI CHẠY
  python 06_llm_label.py sample                    # chọn mẫu: to_label.csv + hand_eval.csv (để chấm tay)
  python src/06_llm_label.py label --model qwen2.5:7b --limit 200 --text-col text  # chạy thử 200 mục, xem tốc độ và phân bố nhãn
  python 06_llm_label.py label --model qwen2.5:7b               # chạy hết; ngắt rồi chạy lại sẽ tiếp tục
Chỉ dùng thư viện chuẩn + numpy + pandas."""
import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

LAB = Path("data/labeling")
DEFAULT_SCHEMA = {
    "fields": {
        "sender_type": {
            "mo_ta": "Người chuyển tiền là ai (suy ra từ tên và từ khóa trong nội dung).",
            "values": {
                "ca_nhan": "một người cụ thể (có họ tên, hoặc chỉ là cá nhân)",
                "gia_dinh_nhom": "gia đình, vợ chồng, nhóm bạn, lớp, hội nhóm nhỏ",
                "to_chuc": "công ty, cơ quan, trường học, đoàn thể, quỹ, đơn vị (ví dụ CTCP, TNHH, UBND, MTTQ)",
                "khong_ro": "không đủ thông tin để biết",
            },
        },
        "content_type": {
            "mo_ta": "Nội dung chính của lời nhắn.",
            "values": {
                "ung_ho_thien_tai": "nói rõ ủng hộ, quyên góp, cứu trợ, giúp đỡ đồng bào vùng bão lũ (kể cả có kèm lời chúc)",
                "chi_ten_chuyen_tien": "chỉ có tên người gửi hoặc chữ 'chuyển tiền', không nêu mục đích",
                "loi_chia_se_cau_chuc": "chủ yếu là lời chia sẻ, cầu chúc, động viên, không nêu rõ ủng hộ hay quyên góp",
                "dieu_chuyen_noi_bo": "chuyển tiền ra theo quyết định (số QĐ, chuyển cho Ủy ban MTTQ tỉnh)",
                "khac": "không thuộc các nhóm trên (không liên quan, vô nghĩa, không đọc được)",
            },
        },
        "nhac_dia_danh": {
            "mo_ta": "Nội dung có nhắc đến một địa danh hoặc vùng cụ thể không (ví dụ miền Bắc, Yên Bái, Làng Nủ, Việt Nam).",
            "values": {"co": "có nhắc địa danh hoặc vùng", "khong": "không nhắc"},
        },
    },
    "examples": [
        {"text": "nguyen van a ung ho ba con vung lu thien tai mien bac",
         "labels": {"sender_type": "ca_nhan", "content_type": "ung_ho_thien_tai", "nhac_dia_danh": "co"}},
        {"text": "pham thi my linh chuyen tien",
         "labels": {"sender_type": "ca_nhan", "content_type": "chi_ten_chuyen_tien", "nhac_dia_danh": "khong"}},
        {"text": "gia dinh nguyen quoc gia hung ung ho cac be vung lu",
         "labels": {"sender_type": "gia_dinh_nhom", "content_type": "ung_ho_thien_tai", "nhac_dia_danh": "khong"}},
        {"text": "cong ty tnhh abc chuyen tien ung ho dong bao thiet hai do con bao so",
         "labels": {"sender_type": "to_chuc", "content_type": "ung_ho_thien_tai", "nhac_dia_danh": "khong"}},
        {"text": "tran thi hang chung tay cung dong bao cau mong moi nguoi binh an",
         "labels": {"sender_type": "ca_nhan", "content_type": "loi_chia_se_cau_chuc", "nhac_dia_danh": "khong"}},
        {"text": "chuyen tien theo qd so ve viec chuyen tien cho uy ban mttq tinh bac ninh de ho tro nhan dan khac phuc hau qua bao so",
         "labels": {"sender_type": "to_chuc", "content_type": "dieu_chuyen_noi_bo", "nhac_dia_danh": "co"}},
    ],
}


def load_schema(path):
    if not Path(path).exists():
        sys.exit(f"Chưa có {path}. Chạy: python 06_llm_label.py init (rồi kiểm tra và sửa bộ nhãn)")
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_system(schema):
    L = ["Bạn gán nhãn cho nội dung chuyển khoản trong sao kê quyên góp cứu trợ bão Yagi (Việt Nam, 09/2024).",
         "Nội dung viết không dấu, có thể viết tắt, sai chính tả hoặc dính chữ. Tên người có thể xuất hiện trong nội dung.",
         "Với mỗi mục, chọn đúng MỘT giá trị cho mỗi trường, chỉ dùng các giá trị cho phép. Không giải thích."]
    for f, spec in schema["fields"].items():
        L.append(f"\nTrường {f}: {spec['mo_ta']}")
        L += [f"- {v}: {d}" for v, d in spec["values"].items()]
    if schema.get("examples"):
        L.append("\nVí dụ:")
        L += [f"{e['text']} => {json.dumps(e['labels'], ensure_ascii=False)}" for e in schema["examples"]]
    return "\n".join(L)


def json_schema(schema):
    props = {"id": {"type": "integer"}}
    props.update({f: {"type": "string", "enum": list(s["values"])} for f, s in schema["fields"].items()})
    return {"type": "object", "required": ["items"],
            "properties": {"items": {"type": "array",
                                     "items": {"type": "object", "properties": props, "required": list(props)}}}}


def call(host, model, system, user, fmt, ctx, timeout=600):
    body = {"model": model, "stream": False, "format": fmt, "keep_alive": "30m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "seed": 42, "num_ctx": ctx, "num_predict": 1500}}
    req = urllib.request.Request(host + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def parse(content, n, schema):
    try:
        obj = json.loads(content)
    except json.JSONDecodeError:
        return {}
    items = obj.get("items", []) if isinstance(obj, dict) else obj
    out = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        i = it.get("id")
        if isinstance(i, int) and 1 <= i <= n and i not in out and \
                all(it.get(f) in s["values"] for f, s in schema["fields"].items()):
            out[i] = {f: it[f] for f in schema["fields"]}
    return out


def label_batch(args, schema, system, fmt, texts):
    """Trả về (dict chỉ số 1..n -> nhãn, thông tin tốc độ). Thử lại từng mục nếu lô thiếu."""
    stats = {"tokens": 0, "sec": 0.0}
    result = {}

    def run(idx_texts):
        user = "Gán nhãn cho các mục sau (trả về đủ mọi id):\n" + "\n".join(f"{i}. {t}" for i, t in idx_texts)
        nonlocal fmt
        try:
            r = call(args.host, args.model, system, user, fmt, args.ctx)
        except urllib.error.HTTPError as e:
            if e.code == 400 and fmt != "json":      # Ollama cũ không hỗ trợ JSON schema
                fmt = "json"
                r = call(args.host, args.model, system, user, fmt, args.ctx)
            else:
                raise
        stats["tokens"] += r.get("eval_count", 0)
        stats["sec"] += r.get("eval_duration", 0) / 1e9
        return parse(r["message"]["content"], max(i for i, _ in idx_texts), schema)

    pairs = list(enumerate(texts, 1))
    got = run(pairs)
    result.update({i: v for i, v in got.items() if i in dict(pairs)})
    for i, t in pairs:                                # mục thiếu hoặc sai: gọi lại từng mục, tối đa 2 lần
        for _ in range(2):
            if i in result:
                break
            one = run([(1, t)])
            if 1 in one:
                result[i] = one[1]
    return result, stats


def cmd_init(args):
    p = Path(args.schema)
    if p.exists() and not args.force:
        sys.exit(f"{p} đã tồn tại (dùng --force để ghi đè)")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(DEFAULT_SCHEMA, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã tạo {p}. Hãy đọc, sửa nhãn và ví dụ cho đúng RQ3 của bạn, rồi chạy tiếp.")


def cmd_sample(args):
    timed = pd.read_csv(args.timed, usecols=["row_id", "amount"], dtype=str, keep_default_na=False)
    timed["amount"] = pd.to_numeric(timed["amount"], errors="coerce")
    rowmap = pd.read_csv(args.rowmap, dtype={"content_id": "int64"})
    cont = pd.read_csv(args.contents, encoding="utf-8-sig", keep_default_na=False)
    cont["content_id"] = cont["content_id"].astype("int64")
    cont["count"] = cont["count"].astype("int64")
    df = timed.merge(rowmap, on="row_id", how="inner")
    df = df[(df["amount"] > 0)]
    valid = set(cont.loc[cont[args.text_col].astype(str).str.strip() != "", "content_id"])
    df = df[df["content_id"].isin(valid)]
    rng = np.random.default_rng(args.seed)
    picked = df.iloc[rng.choice(len(df), size=min(args.rows, len(df)), replace=False)]["content_id"]
    uni = list(dict.fromkeys(picked.tolist()))                      # duy nhất, giữ thứ tự ngẫu nhiên
    top = cont[cont["content_id"].isin(valid)].nlargest(args.top, "count")["content_id"].tolist()
    ev = set(uni[:args.eval])
    ids = list(dict.fromkeys(uni + top))
    c = cont.set_index("content_id")
    out = pd.DataFrame({"content_id": ids})
    out["text"] = c.loc[ids, args.text_col].values
    out["count"] = c.loc[ids, "count"].values
    out["source"] = ["uniform" if i in set(uni) else "top" for i in ids]
    out["is_eval"] = [int(i in ev) for i in ids]
    LAB.mkdir(parents=True, exist_ok=True)
    out.to_csv(LAB / "to_label.csv", index=False, encoding="utf-8-sig")
    schema = load_schema(args.schema)
    hand = out[out["is_eval"] == 1][["content_id", "text", "count"]].copy()
    hand["raw_example"] = c.loc[hand["content_id"], "example"].values if "example" in c.columns else ""
    for f in schema["fields"]:
        hand[f] = ""
    hand.to_csv(LAB / "hand_eval.csv", index=False, encoding="utf-8-sig")
    print(f"Hàng hợp lệ (số tiền > 0, nội dung không rỗng): {len(df):,}")
    print(f"to_label.csv: {len(out):,} nội dung ({(out.source == 'uniform').sum():,} từ mẫu đều theo dòng, "
          f"{(out.source == 'top').sum():,} chỉ từ top-{args.top} phổ biến), tổng dòng phủ: {out['count'].sum():,}")
    print(f"hand_eval.csv: {len(hand):,} nội dung để chấm tay, điền các cột {list(schema['fields'])}")
    print("LƯU Ý: các mục is_eval=1 phải loại khỏi tập huấn luyện bộ phân loại sau này.")


def cmd_label(args):
    schema = load_schema(args.schema)
    system, fmt = build_system(schema), json_schema(schema)
    inp = pd.read_csv(args.input, encoding="utf-8-sig", keep_default_na=False).sort_values("content_id")
    out = Path(args.out or LAB / f"labels_llm_{args.model.replace(':', '_').replace('/', '_')}.jsonl")
    done = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if "labels" in r:
                done.add(str(r["content_id"]))
    todo = inp[~inp["content_id"].astype(str).isin(done)]
    if args.limit:
        todo = todo.head(args.limit)
    print(f"Model {args.model}: đã xong {len(done):,}, còn {len(todo):,} mục trong lần chạy này, lô {args.batch}")
    meta = {"model": args.model, "batch": args.batch, "ctx": args.ctx, "temperature": 0, "seed": 42,
            "schema_sha1": hashlib.sha1(json.dumps(schema, sort_keys=True).encode()).hexdigest()[:12],
            "system_sha1": hashlib.sha1(system.encode()).hexdigest()[:12],
            "started": datetime.now().isoformat(timespec="seconds")}
    try:
        tags = json.loads(urllib.request.urlopen(args.host + "/api/tags", timeout=30).read())
        meta["digest"] = next((m["digest"] for m in tags["models"] if m["name"] == args.model), None)
        meta["ollama_version"] = json.loads(urllib.request.urlopen(args.host + "/api/version", timeout=30).read()).get("version")
    except Exception as e:  # noqa: BLE001
        print(f"[cảnh báo] không đọc được digest/phiên bản Ollama: {e}")
    out.parent.mkdir(parents=True, exist_ok=True)
    Path(str(out) + ".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    t0, n_ok, n_err, tok, gsec = time.time(), 0, 0, 0, 0.0
    rows = todo.to_dict("records")
    with open(out, "a", encoding="utf-8") as f:
        for s in range(0, len(rows), args.batch):
            chunk = rows[s:s + args.batch]
            res, st = label_batch(args, schema, system, fmt, [str(r[args.text_col]) for r in chunk])
            tok += st["tokens"]; gsec += st["sec"]
            for i, r in enumerate(chunk, 1):
                if i in res:
                    content_id = r["content_id"]
                    if isinstance(content_id, np.generic):
                        content_id = content_id.item()
                    f.write(json.dumps({"content_id": content_id, "labels": res[i]}, ensure_ascii=False) + "\n")
                    n_ok += 1
                else:
                    content_id = r["content_id"]
                    if isinstance(content_id, np.generic):
                        content_id = content_id.item()
                    f.write(json.dumps({"content_id": content_id, "error": "no_valid_label"}) + "\n")
                    n_err += 1
            f.flush()
            if (s // args.batch) % 10 == 0 or s + args.batch >= len(rows):
                el = time.time() - t0
                rate = (n_ok + n_err) / el
                eta = (len(rows) - n_ok - n_err) / rate / 60 if rate else 0
                print(f"  {n_ok + n_err:,}/{len(rows):,} mục | {rate:.2f} mục/giây | "
                      f"{tok / gsec if gsec else 0:.0f} token/giây | lỗi {n_err} | còn khoảng {eta:.0f} phút")
    print(f"Xong lần chạy: {n_ok:,} có nhãn, {n_err:,} lỗi (sẽ được thử lại ở lần chạy sau). Ghi vào {out}")
    lab = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    lab = [x["labels"] for x in lab if "labels" in x]
    if lab:
        df = pd.DataFrame(lab)
        for c in df.columns:
            print(f"\nPhân bố {c}:\n{(df[c].value_counts(normalize=True) * 100).round(1).to_string()}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["init", "sample", "label"])
    ap.add_argument("--schema", default=str(LAB / "labels.json"))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--timed", default="data/processed/vcb_timed.csv")
    ap.add_argument("--rowmap", default="data/processed/row_content_id.csv")
    ap.add_argument("--contents", default="reports/contents/unique_contents.csv")
    ap.add_argument("--text-col", default="norm", help="norm (đã chuẩn hóa) hoặc example (nguyên văn)")
    ap.add_argument("--rows", type=int, default=30000, help="số dòng lấy mẫu đều để chọn nội dung")
    ap.add_argument("--top", type=int, default=1500, help="thêm top-K nội dung phổ biến nhất")
    ap.add_argument("--eval", type=int, default=500, help="số nội dung dành cho chấm tay")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--input", default=str(LAB / "to_label.csv"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--model", default="qwen2.5:7b")
    ap.add_argument("--host", default="http://localhost:11434")
    ap.add_argument("--batch", type=int, default=10)
    ap.add_argument("--ctx", type=int, default=4096)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    {"init": cmd_init, "sample": cmd_sample, "label": cmd_label}[args.cmd](args)


if __name__ == "__main__":
    main()
