"""Create a fresh manual-evaluation CSV with noise-stripped original-case text."""
import argparse
import sys
from pathlib import Path

import pandas as pd

from norm_v2 import normalize_v2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="data/labeling/hand_eval_v2.csv")
    parser.add_argument("--out", default="data/labeling/hand_eval_v2_keepcase.csv")
    args = parser.parse_args()

    source = Path(args.input)
    output = Path(args.out)
    if output.exists():
        sys.exit(f"Từ chối ghi đè file đã có: {output}. Hãy chọn tên mới.")
    if source.resolve() == output.resolve():
        sys.exit("File đầu ra phải khác file đầu vào.")

    df = pd.read_csv(source, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    if "raw_example" not in df.columns:
        sys.exit(f"Không thấy cột 'raw_example'; các cột hiện có: {list(df.columns)}")

    df["text_keepcase"] = df["raw_example"].map(
        lambda value: normalize_v2(value, keep_case=True)
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output, index=False, encoding="utf-8-sig")
    print(f"Đã ghi {output}: {len(df):,} dòng")
    print(f"text_keepcase rỗng: {int(df['text_keepcase'].str.strip().eq('').sum()):,}")


if __name__ == "__main__":
    main()
