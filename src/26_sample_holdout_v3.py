#!/usr/bin/env python3
"""Prepare an unlabeled, model-stratified holdout for manual annotation."""
import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
import yaml

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIELDS = ["sender_type", "content_type", "nhac_dia_danh"]
STRATA = ["ca_nhan", "gia_dinh_nhom", "to_chuc", "khong_ro"]
DEFAULT_OLD_TEST = [
    ROOT / "data" / "labeling" / "hand_eval_v2_test.csv",
    ROOT / "data" / "labeling" / "hand_eval_v2_filled.csv",
]
OUTPUT_NAMES = [
    "hand_eval_v3_test.csv",
    "hand_eval_v3_sampling_meta.csv",
    "hand_eval_v3_sampling_meta.json",
]
REPORT_PATH = ROOT / "reports" / "labeling" / "holdout_v3_sampling.md"
PREDICT_BATCH_SIZE = 20_000


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Không nạp được module từ {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve_path(path: str | Path) -> Path:
    value = Path(path)
    return value.resolve() if value.is_absolute() else (ROOT / value).resolve()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy đầu vào: {path}")
    return pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)


def require_columns(frame: pd.DataFrame, columns: set[str], path: Path) -> None:
    missing = columns - set(frame.columns)
    if missing:
        raise ValueError(f"{path} thiếu cột: {sorted(missing)}")


def get_seed(requested_seed: int | None, settings_path: Path) -> tuple[int, str]:
    if requested_seed is not None:
        return requested_seed, "CLI"
    if settings_path.is_file():
        settings = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}
        configured = settings.get("seed", 42)
        if not isinstance(configured, int) or isinstance(configured, bool):
            raise ValueError(f"Seed trong {settings_path} phải là số nguyên.")
        return configured, str(settings_path)
    return 42, "mặc định 42 (không có config/settings.yaml)"


def balanced_interleave(groups: dict[str, pd.DataFrame]) -> pd.DataFrame:
    order = []
    max_rows = max((len(groups[label]) for label in STRATA), default=0)
    for index in range(max_rows):
        for label in STRATA:
            if index < len(groups[label]):
                order.append(groups[label].iloc[index])
    if not order:
        return pd.DataFrame(columns=next(iter(groups.values())).columns)
    return pd.DataFrame(order).reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", default="data/labeling/hand_eval_v2.csv")
    parser.add_argument(
        "--old-test",
        action="append",
        default=None,
        help="Có thể lặp lại; mặc định loại cả test template và bản đã chấm v2.",
    )
    parser.add_argument(
        "--org-candidates",
        default="data/labeling/org_rule_candidates_v2_balanced.csv",
    )
    parser.add_argument("--pool", default="data/labeling/to_label_v2.csv")
    parser.add_argument("--n-per-stratum", type=int, default=75)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--out-dir", default="data/labeling")
    args = parser.parse_args()

    if args.n_per_stratum < 1:
        parser.error("--n-per-stratum phải lớn hơn 0.")

    sys.path.insert(0, str(SRC))
    legacy = load_module(SRC / "03_unique_contents.py", "legacy_unique_contents")
    holdout_eval = load_module(SRC / "09_holdout_eval.py", "holdout_eval")
    normalize = legacy.normalize
    make_model = holdout_eval.make_model

    dev_path = resolve_path(args.dev)
    old_test_paths = (
        [resolve_path(item) for item in args.old_test]
        if args.old_test
        else DEFAULT_OLD_TEST
    )
    org_path = resolve_path(args.org_candidates)
    pool_path = resolve_path(args.pool)
    template_path = ROOT / "data" / "labeling" / "hand_eval_v2_test.csv"
    schema_path = ROOT / "data" / "labeling" / "labels_v3.json"
    settings_path = ROOT / "config" / "settings.yaml"
    out_dir = resolve_path(args.out_dir)
    output_paths = [out_dir / name for name in OUTPUT_NAMES]
    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"--out-dir không phải thư mục: {out_dir}")
    for path in output_paths + [REPORT_PATH]:
        if path.exists():
            raise FileExistsError(f"Từ chối ghi đè file đã có: {path}")

    seed, seed_source = get_seed(args.seed, settings_path)
    if seed < 0 or seed > 2**32 - 1:
        raise ValueError("Seed phải nằm trong khoảng 0 đến 2**32 - 1.")

    dev = read_csv(dev_path)
    old_tests = [(path, read_csv(path)) for path in old_test_paths]
    org_candidates = read_csv(org_path)
    pool = read_csv(pool_path)
    template = read_csv(template_path)
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    require_columns(dev, {"content_id", "text", "sender_type"}, dev_path)
    require_columns(pool, {"content_id", "text"}, pool_path)
    require_columns(org_candidates, {"content_id", "text"}, org_path)
    require_columns(template, {"content_id", "text", *FIELDS, "review_status"}, template_path)
    if not isinstance(schema.get("fields"), dict) or list(schema["fields"]) != FIELDS:
        raise ValueError(f"Schema {schema_path} không khớp ba trường nhãn của template.")
    if list(template.columns) != list(read_csv(old_test_paths[0]).columns):
        raise ValueError("Template holdout không khớp cấu trúc của hand_eval_v2_test.csv.")
    if any(template[field].astype(str).str.strip().ne("").any() for field in FIELDS):
        raise ValueError(f"Template {template_path} có nhãn không rỗng.")
    if template["review_status"].astype(str).str.strip().ne("").any():
        raise ValueError(f"Template {template_path} có review_status không rỗng.")
    if pool["content_id"].duplicated().any():
        raise ValueError("Pool có content_id trùng.")
    if dev["content_id"].duplicated().any():
        raise ValueError("Dev có content_id trùng.")

    target_labels = set(FIELDS)
    nonblank_pool_labels = [
        column for column in target_labels & set(pool.columns)
        if pool[column].astype(str).str.strip().ne("").any()
    ]
    if nonblank_pool_labels:
        raise ValueError(
            "Pool có nhãn đích đã điền; từ chối tránh dùng nhãn của tập mới: "
            + ", ".join(sorted(nonblank_pool_labels))
        )

    pool_before = len(pool)
    pool_ids = pool["content_id"].astype(str).str.strip()
    pool_norm = pool["text"].map(normalize)
    if pool_ids.eq("").any():
        raise ValueError("Pool có content_id rỗng.")
    if pool_norm.eq("").any():
        raise ValueError("Pool có nội dung rỗng sau chuẩn hóa v1.")

    exclusion_sources = [("dev", dev_path, dev)]
    exclusion_sources.extend(
        (f"old_test_{index + 1}", path, frame)
        for index, (path, frame) in enumerate(old_tests)
    )
    exclusion_sources.append(("org_candidates", org_path, org_candidates))

    remaining = pd.Series(True, index=pool.index)
    exclusion_counts = []
    for name, path, frame in exclusion_sources:
        require_columns(frame, {"content_id", "text"}, path)
        source_ids = set(frame["content_id"].astype(str).str.strip())
        source_norm = {
            value for value in frame["text"].map(normalize).tolist() if value
        }
        id_match = pool_ids.isin(source_ids)
        text_match = pool_norm.isin(source_norm)
        match = id_match | text_match
        effective = int((remaining & match).sum())
        exclusion_counts.append(
            {
                "source": name,
                "path": str(path),
                "initial_pool_id_matches": int(id_match.sum()),
                "initial_pool_normalized_text_matches": int(text_match.sum()),
                "initial_pool_either_matches": int(match.sum()),
                "effective_rows_removed": effective,
            }
        )
        remaining &= ~match

    candidates = pool.loc[remaining].copy()
    candidates["normalized_v1"] = pool_norm.loc[remaining]
    pool_after = len(candidates)
    if not pool_after:
        raise ValueError("Pool rỗng sau khi loại các nội dung đã dùng.")

    if dev["sender_type"].astype(str).str.strip().eq("").any():
        raise ValueError("Dev có sender_type rỗng; không thể fit mô hình theo yêu cầu.")
    if dev["text"].astype(str).str.strip().eq("").any():
        raise ValueError("Dev có text rỗng; không thể fit mô hình theo yêu cầu.")
    review_status_needs_review = (
        int(dev["review_status"].astype(str).str.strip().eq("needs_review").sum())
        if "review_status" in dev
        else 0
    )
    unexpected_labels = set(dev["sender_type"].astype(str)) - set(STRATA)
    if unexpected_labels:
        raise ValueError(f"Dev chứa sender_type ngoài schema: {sorted(unexpected_labels)}")

    model = make_model()
    model.fit(dev["text"].astype(str), dev["sender_type"].astype(str))
    probability_chunks = []
    texts = candidates["text"].astype(str)
    for start in range(0, len(texts), PREDICT_BATCH_SIZE):
        probability_chunks.append(
            model.predict_proba(texts.iloc[start:start + PREDICT_BATCH_SIZE])
        )
    probabilities = np.vstack(probability_chunks)
    class_labels = list(model.classes_)
    predicted_indexes = np.argmax(probabilities, axis=1)
    candidates["predicted_label"] = [
        class_labels[index] for index in predicted_indexes
    ]
    candidates["predicted_probability"] = probabilities[
        np.arange(len(candidates)), predicted_indexes
    ]
    unexpected_predictions = set(candidates["predicted_label"]) - set(STRATA)
    if unexpected_predictions:
        raise ValueError(
            f"Mô hình dự đoán lớp ngoài các tầng đã định: {sorted(unexpected_predictions)}"
        )

    stratum_sizes = {
        label: int(candidates["predicted_label"].eq(label).sum())
        for label in STRATA
    }
    selected_groups = {}
    sampled_counts = {}
    for label in STRATA:
        stratum = candidates[candidates["predicted_label"].eq(label)]
        size = len(stratum)
        take = min(args.n_per_stratum, size)
        sampled_counts[label] = take
        chosen = stratum.sample(n=take, random_state=seed).copy()
        chosen["stratum"] = label
        chosen["stratum_size"] = size
        chosen["inclusion_probability"] = take / size if size else 0.0
        chosen = chosen.sample(frac=1, random_state=seed).reset_index(drop=True)
        selected_groups[label] = chosen

    selected = balanced_interleave(selected_groups)
    selected = selected.reset_index(drop=True)
    selected.insert(0, "id", np.arange(1, len(selected) + 1))
    selected["predicted_probability"] = selected["predicted_probability"].astype(float)
    selected["stratum_size"] = selected["stratum_size"].astype(int)
    selected["inclusion_probability"] = selected["inclusion_probability"].astype(float)

    manual = pd.DataFrame()
    for column in template.columns:
        if column in selected.columns:
            manual[column] = selected[column].astype(str)
        else:
            manual[column] = ""
    for field in FIELDS + ["review_status"]:
        manual[field] = ""

    expected_n = sum(sampled_counts.values())
    assert len(selected) == expected_n
    assert manual["content_id"].is_unique
    assert manual[FIELDS].apply(lambda col: col.astype(str).str.strip().eq("").all()).all()
    assert manual["review_status"].astype(str).str.strip().eq("").all()
    assert list(manual.columns) == list(template.columns)

    excluded_ids = set()
    excluded_norms = set()
    for _, _, frame in exclusion_sources:
        excluded_ids.update(frame["content_id"].astype(str).str.strip())
        excluded_norms.update(
            value for value in frame["text"].map(normalize).tolist() if value
        )
    assert not set(manual["content_id"]).intersection(excluded_ids)
    assert not set(manual["text"].map(normalize)).intersection(excluded_norms)

    meta = selected[
        [
            "id",
            "content_id",
            "stratum",
            "predicted_label",
            "predicted_probability",
            "stratum_size",
            "inclusion_probability",
        ]
    ].copy()

    supporting_inputs = [
        dev_path,
        *old_test_paths,
        org_path,
        pool_path,
        template_path,
        schema_path,
        settings_path,
        SRC / "03_unique_contents.py",
        SRC / "09_holdout_eval.py",
    ]
    input_hashes = {
        str(path): sha256_file(path)
        for path in dict.fromkeys(path.resolve() for path in supporting_inputs)
        if path.is_file()
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    manual.to_csv(output_paths[0], index=False, encoding="utf-8-sig")
    meta.to_csv(output_paths[1], index=False, encoding="utf-8-sig")

    metadata = {
        "seed": seed,
        "seed_source": seed_source,
        "n_per_stratum": args.n_per_stratum,
        "pool_path": str(pool_path),
        "pool_size_before_filtering": pool_before,
        "pool_size_after_filtering": pool_after,
        "excluded_by_source": exclusion_counts,
        "stratum_sizes": stratum_sizes,
        "sampled_per_stratum": sampled_counts,
        "selected_rows": len(manual),
        "training_rows": len(dev),
        "training_review_status_needs_review_rows_included": review_status_needs_review,
        "training_labels": "hand_eval_v2.csv: sender_type; text",
        "model": "make_model() from src/09_holdout_eval.py",
        "normalization": "normalize() from src/03_unique_contents.py",
        "inclusion_probability_by_stratum": {
            label: sampled_counts[label] / stratum_sizes[label]
            if stratum_sizes[label]
            else 0.0
            for label in STRATA
        },
        "python_version": sys.version.split()[0],
        "library_versions": {
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "scikit_learn": sklearn.__version__,
            "pyyaml": yaml.__version__,
        },
        "sha256_inputs": input_hashes,
        "sha256_hand_eval_v3_test": sha256_file(output_paths[0]),
    }
    output_paths[2].write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# Lấy mẫu holdout v3 để chấm tay",
        "",
        "## Nguồn và loại trừ",
        "",
        f"Pool: `{pool_path}` ({pool_before:,} nội dung v2). Đây là cùng nguồn `to_label_v2.csv` "
        "đã dùng cho tập dev và holdout v2; không dùng `unique_contents.csv` của nhánh chuẩn hóa v1.",
        "",
        f"Sau khi loại theo ID hoặc nội dung chuẩn hóa bằng `normalize()` từ "
        f"`src/03_unique_contents.py`, pool còn {pool_after:,} nội dung.",
        "",
        "| Nguồn loại trừ | Khớp ID trong pool ban đầu | Khớp nội dung chuẩn hóa | Khớp bất kỳ | Bị loại tăng thêm |",
        "|---|---:|---:|---:|---:|",
    ]
    for item in exclusion_counts:
        lines.append(
            f"| {Path(item['path']).name} | {item['initial_pool_id_matches']:,} | "
            f"{item['initial_pool_normalized_text_matches']:,} | "
            f"{item['initial_pool_either_matches']:,} | "
            f"{item['effective_rows_removed']:,} |"
        )
    lines.extend(
        [
            "",
            "Cột “bị loại tăng thêm” phân bổ mỗi nội dung trùng cho nguồn đầu tiên trong thứ tự trên; "
            "cột “khớp bất kỳ” tính riêng trên pool ban đầu nên có thể trùng giữa các nguồn.",
            "",
            "## Mô hình và lấy mẫu",
            "",
            f"Fit TF-IDF ký tự + Logistic Regression bằng `make_model()` của "
            f"`src/09_holdout_eval.py` trên {len(dev):,} dòng `hand_eval_v2.csv` "
            "(chỉ dùng `text` và `sender_type`). Mô hình chỉ dự đoán nhãn và xác suất "
            "trên pool còn lại để tạo tầng; không dùng nhãn của holdout mới để fit hay đánh giá.",
            "",
            f"Lưu ý dữ liệu train: có {review_status_needs_review} dòng mang "
            "`review_status=needs_review` nhưng nhãn đã điền; dòng này được giữ trong fit "
            "để dùng tập dev theo đúng yêu cầu.",
            "",
            f"Seed: {seed} (nguồn: {seed_source}); lấy tối đa {args.n_per_stratum} dòng mỗi tầng "
            "theo nhãn dự đoán. Mỗi tầng được lấy mẫu ngẫu nhiên rồi trộn xen kẽ theo vòng.",
            "",
            "| Tầng dự đoán | Kích thước tầng | Số lấy | Xác suất chọn mỗi dòng |",
            "|---|---:|---:|---:|",
        ]
    )
    for label in STRATA:
        size = stratum_sizes[label]
        probability = sampled_counts[label] / size if size else 0.0
        lines.append(
            f"| {label} | {size:,} | {sampled_counts[label]:,} | {probability:.6f} |"
        )
    lines.extend(
        [
            "",
            "Lấy mẫu phân tầng nhằm tăng số trường hợp được kiểm tra ở các lớp ít phổ biến; "
            "do phân bố mẫu được cân bằng theo dự đoán, accuracy trên holdout này không đại diện "
            "cho phân bố thật nếu không áp dụng trọng số lấy mẫu.",
            "",
            f"File chấm tay giữ nguyên cấu trúc cột của `hand_eval_v2_test.csv`; các nhãn và "
            f"`review_status` để trống. SHA-256: "
            f"`{metadata['sha256_hand_eval_v3_test']}`.",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")

    print("Tóm tắt số dòng theo tầng (dự đoán):")
    print(
        pd.DataFrame(
            {
                "stratum_size": pd.Series(stratum_sizes),
                "sampled": pd.Series(sampled_counts),
                "inclusion_probability": pd.Series(
                    metadata["inclusion_probability_by_stratum"]
                ),
            }
        ).to_string()
    )
    print(f"\nĐã tạo: {output_paths[0]}")
    print(f"Metadata: {output_paths[1]}, {output_paths[2]}")
    print(f"Báo cáo: {REPORT_PATH}")
    print(f"SHA-256 hand_eval_v3_test.csv: {metadata['sha256_hand_eval_v3_test']}")


if __name__ == "__main__":
    main()
