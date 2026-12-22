"""sha256 + số dòng (csv.reader) cho data/raw, và so sánh parsed_006 gốc với bản lỗi.
python 02_checksums.py [thư_mục_gốc_project]  ->  checksums.txt"""
import csv
import glob
import hashlib
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

root = sys.argv[1] if len(sys.argv) > 1 else "."
raw = os.path.join(root, "data", "raw")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def n_rows(path):
    csv.field_size_limit(1 << 28)
    with open(path, newline="", encoding="utf-8-sig") as f:
        return sum(1 for _ in csv.reader(f))


lines = []
for dirpath, _, files in sorted(os.walk(raw)):
    for name in sorted(files):
        p = os.path.join(dirpath, name)
        rows = n_rows(p) if name.lower().endswith(".csv") else ""
        lines.append(f"{sha256(p)}  {os.path.getsize(p)}  {rows}  {os.path.relpath(p, root)}")
out = os.path.join(root, "checksums.txt")
with open(out, "w", encoding="utf-8") as f:
    f.write("# sha256  bytes  csv_rows  path\n" + "\n".join(lines) + "\n")
print(f"Đã ghi {out} ({len(lines)} file)")

print("\nparsed_006:")
for p in sorted(glob.glob(os.path.join(root, "**", "*parsed_006*"), recursive=True)):
    print(f"  {os.path.relpath(p, root)}: sha256={sha256(p)[:16]}…, csv_rows={n_rows(p):,}")
