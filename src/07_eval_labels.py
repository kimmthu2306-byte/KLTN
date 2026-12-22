"""So nhãn LLM với nhãn chấm tay: accuracy, macro-F1, Cohen's kappa (kèm khoảng tin cậy bootstrap),
precision/recall từng lớp và ma trận nhầm lẫn.
  python 07_eval_labels.py --pred data/labeling/benchmark_3b.jsonl
Cần hand_eval.csv đã điền các cột nhãn (dòng chưa điền hoặc điền sai giá trị sẽ bị bỏ và được báo)."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def kappa(a, b, classes):
    idx = {c: i for i, c in enumerate(classes)}
    m = np.zeros((len(classes), len(classes)))
    for x, y in zip(a, b):
        m[idx[x], idx[y]] += 1
    n = m.sum()
    po = np.trace(m) / n
    pe = (m.sum(0) * m.sum(1)).sum() / n**2
    return (po - pe) / (1 - pe) if pe < 1 else float("nan")


def macro_f1(a, b, classes):
    f = []
    for c in classes:
        tp = sum(1 for x, y in zip(a, b) if x == c and y == c)
        fp = sum(1 for x, y in zip(a, b) if x != c and y == c)
        fn = sum(1 for x, y in zip(a, b) if x == c and y != c)
        if tp + fp + fn == 0:
            continue                      # lớp không xuất hiện ở cả hai bên
        p = tp / (tp + fp) if tp + fp else 0
        r = tp / (tp + fn) if tp + fn else 0
        f.append(2 * p * r / (p + r) if p + r else 0)
    return float(np.mean(f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hand", default="data/labeling/hand_eval.csv")
    ap.add_argument("--pred", required=True)
    ap.add_argument("--schema", default="data/labeling/labels.json")
    ap.add_argument("--boot", type=int, default=1000)
    args = ap.parse_args()

    schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
    hand = pd.read_csv(args.hand, encoding="utf-8-sig", keep_default_na=False, dtype=str)
    pred = {}
    for line in Path(args.pred).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if "labels" in r:
            pred[str(r["content_id"])] = r["labels"]
    rng = np.random.default_rng(0)
    for f, spec in schema["fields"].items():
        classes = list(spec["values"])
        eligible = hand
        if "review_status" in hand.columns:
            eligible = hand[hand["review_status"] != "needs_review"]
        rows = eligible[(eligible[f].isin(classes)) & (eligible["content_id"].isin(pred))]
        skipped = len(hand) - len(rows)
        y = rows[f].tolist()
        p = [pred[c][f] for c in rows["content_id"]]
        n = len(y)
        print(f"\n===== {f}: {n} mục so sánh ({skipped} mục bỏ: chưa chấm, sai giá trị hoặc chưa có nhãn LLM) =====")
        if n < 30:
            print("Quá ít mục để đánh giá.")
            continue
        acc = np.mean([a == b for a, b in zip(y, p)])
        ks, fs = [], []
        for _ in range(args.boot):
            s = rng.integers(0, n, n)
            ys, ps = [y[i] for i in s], [p[i] for i in s]
            ks.append(kappa(ys, ps, classes)); fs.append(macro_f1(ys, ps, classes))
        k, f1 = kappa(y, p, classes), macro_f1(y, p, classes)
        ci = lambda v: f"[{np.nanpercentile(v, 2.5):.3f}, {np.nanpercentile(v, 97.5):.3f}]"
        print(f"accuracy {acc:.3f} | Cohen's kappa {k:.3f} {ci(ks)} | macro-F1 {f1:.3f} {ci(fs)}")
        print("Phân bố: chấm tay vs LLM (%)")
        print(pd.DataFrame({"tay": pd.Series(y).value_counts(normalize=True) * 100,
                            "llm": pd.Series(p).value_counts(normalize=True) * 100}).reindex(classes).fillna(0).round(1).to_string())
        pr = []
        for c in classes:
            tp = sum(1 for a, b in zip(y, p) if a == c and b == c)
            fp = sum(1 for a, b in zip(y, p) if a != c and b == c)
            fn = sum(1 for a, b in zip(y, p) if a == c and b != c)
            pr.append((c, tp + fn, round(tp / (tp + fp), 3) if tp + fp else float("nan"),
                       round(tp / (tp + fn), 3) if tp + fn else float("nan")))
        print(pd.DataFrame(pr, columns=["lớp", "n_tay", "precision", "recall"]).to_string(index=False))
        print("Ma trận nhầm lẫn (hàng = chấm tay, cột = LLM):")
        print(pd.crosstab(pd.Categorical(y, classes), pd.Categorical(p, classes),
                          rownames=["tay"], colnames=["llm"], dropna=False).to_string())


if __name__ == "__main__":
    main()
