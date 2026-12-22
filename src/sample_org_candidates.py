"""Sample organization-keyword candidates for human verification, not auto-labeling."""
import argparse
import re
import sys
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


RULES = {
    "ctcp": re.compile(r"\bctcp\b"),
    "tnhh": re.compile(r"\btnhh\b"),
    "cong_ty": re.compile(r"\bcong ty\b"),
    "ubnd": re.compile(r"\bubnd\b"),
    "uy_ban": re.compile(r"\buy ban\b"),
    "truong": re.compile(r"\btruong\b"),
    "hoi": re.compile(r"\bhoi\b"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="data/labeling/to_label_v2.csv")
    parser.add_argument("--out", default="data/labeling/org_rule_candidates_v2_balanced.csv")
    parser.add_argument("--exclude-hand", default="data/labeling/hand_eval_v2.csv")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    source = Path(args.input)
    output = Path(args.out)
    exclude_path = Path(args.exclude_hand)
    if output.exists():
        sys.exit(f"Từ chối ghi đè file đã có: {output}. Hãy chọn tên mới.")
    if args.limit < 1:
        sys.exit("--limit phải lớn hơn 0.")
    df = pd.read_csv(source, encoding="utf-8-sig", keep_default_na=False)
    required = {"content_id", "text"}
    if not required.issubset(df.columns):
        sys.exit(f"Thiếu cột {sorted(required - set(df.columns))} trong {source}")
    if not exclude_path.exists():
        sys.exit(f"Không tìm thấy file loại trừ mẫu đã chấm tay: {exclude_path}")
    reviewed = pd.read_csv(
        exclude_path, encoding="utf-8-sig", dtype=str, keep_default_na=False
    )
    if "content_id" not in reviewed.columns:
        sys.exit(f"Không thấy cột 'content_id' trong {exclude_path}")

    text = df["text"].astype(str).str.lower()
    matched = pd.DataFrame(
        {name: text.map(lambda value, rule=rule: bool(rule.search(value)))
         for name, rule in RULES.items()},
        index=df.index,
    )
    pool = df.loc[
        matched.any(axis=1)
        & ~df["content_id"].astype(str).isin(set(reviewed["content_id"]))
    ].copy()
    pool_matches = matched.loc[pool.index]
    candidates = []
    selected = set()
    base, remainder = divmod(args.limit, len(RULES))
    for index, name in enumerate(RULES):
        quota = base + (index < remainder)
        available = pool.loc[pool_matches[name] & ~pool["content_id"].isin(selected)]
        chosen = available.sample(
            n=min(quota, len(available)), random_state=args.seed + index
        )
        candidates.append(chosen)
        selected.update(chosen["content_id"].astype(str))

    candidates = pd.concat(candidates).drop_duplicates("content_id")
    if len(candidates) < args.limit:
        remaining = pool.loc[~pool["content_id"].astype(str).isin(selected)]
        fill = remaining.sample(
            n=min(args.limit - len(candidates), len(remaining)),
            random_state=args.seed + len(RULES),
        )
        candidates = pd.concat([candidates, fill])
    candidates = candidates.copy()
    selected_indexes = candidates.index
    candidates["matched_rules"] = matched.loc[selected_indexes].apply(
        lambda row: "|".join(row.index[row].tolist()), axis=1
    )
    columns = ["content_id", "text"]
    if "n" in candidates.columns:
        columns.append("n")
    candidates = candidates[columns + ["matched_rules"]]
    candidates["rule_candidate"] = "to_chuc"
    candidates["manual_sender_type"] = ""
    candidates = candidates.sample(frac=1, random_state=args.seed).reset_index(drop=True)

    output.parent.mkdir(parents=True, exist_ok=True)
    candidates.to_csv(output, index=False, encoding="utf-8-sig")
    print(f"Pool khớp từ khóa ngoài mẫu đã chấm: {len(pool):,}")
    print(f"Đã ghi {len(candidates):,} mẫu cần chấm tay vào {output}")
    print(f"Từ khóa trong mẫu: {candidates['matched_rules'].str.split('|').explode().value_counts().to_dict()}")
    print("rule_candidate chỉ là ứng viên; chưa phải nhãn đã xác nhận.")


if __name__ == "__main__":
    main()
