import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from ch3_eda import config


def check_row_count(frame, expected, label="table"):
    actual = len(frame)
    if actual != expected:
        raise ValueError(f"{label}: expected {expected:,} rows, found {actual:,}")
    return actual


def read_csv_strings(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"CSV not found: {path}")
    return pd.read_csv(
        path,
        dtype=str,
        keep_default_na=False,
        encoding="utf-8-sig",
        low_memory=False,
    )


def parse_vnd(value):
    if value is None or value is pd.NA:
        return pd.NA
    try:
        if pd.isna(value):
            return pd.NA
    except (TypeError, ValueError):
        pass

    text = str(value).strip().replace("\u00a0", "")
    if not text or text.lower() in {"nan", "none", "null", "-"}:
        return pd.NA

    negative = text.startswith("-") or (text.startswith("(") and text.endswith(")"))
    if re.fullmatch(r"[+-]?\d+\.0+", text):
        result = int(float(text))
        return -abs(result) if negative else result

    digits = re.sub(r"\D", "", text)
    if not digits:
        raise ValueError(f"Cannot parse VND amount: {value!r}")
    result = int(digits)
    return -result if negative else result


def _column(frame, name):
    columns = {str(column).strip().casefold(): column for column in frame.columns}
    return columns.get(name.casefold())


def _raw_column(frame, name):
    column = _column(frame, name)
    if column is None:
        return pd.Series("", index=frame.index, dtype="string")
    return frame[column].astype("string").fillna("")


def _nullable_integer(series):
    return pd.to_numeric(series.replace("", pd.NA), errors="coerce").astype("Int64")


def standardize_raw_frame(frame, cohort, bank, source_file, source_rows=None):
    """Convert one extracted CSV to the common, text-minimized analysis schema."""
    frame = frame.reset_index(drop=True)
    row_count = len(frame)
    if source_rows is None:
        source_rows = np.arange(1, row_count + 1, dtype=np.int64)
    if len(source_rows) != row_count:
        raise ValueError(f"{source_file}: source row index length does not match data")

    raw_date = _raw_column(frame, "Date")
    raw_time = _raw_column(frame, "Time")
    transaction_date = pd.to_datetime(raw_date, dayfirst=True, errors="coerce").dt.normalize()
    event_time = pd.to_datetime(
        raw_date.str.strip() + " " + raw_time.str.strip(),
        dayfirst=True,
        errors="coerce",
    )
    debit_raw = _raw_column(frame, "DebitAmount")
    credit_raw = _raw_column(frame, "CreditAmount")
    amount_in = pd.Series(
        pd.array(credit_raw.map(parse_vnd), dtype="Int64"), index=frame.index
    )
    amount_out = pd.Series(
        pd.array(debit_raw.map(parse_vnd), dtype="Int64"), index=frame.index
    )
    has_amount = amount_in.notna() | amount_out.notna()
    amount_net = (
        amount_in.fillna(0).astype("Int64") - amount_out.fillna(0).astype("Int64")
    ).where(has_amount).astype("Int64")

    source_path = Path(source_file)
    source_path_text = source_path.as_posix()
    page_id = _nullable_integer(_raw_column(frame, "PageId"))
    stt_column = _column(frame, "STT")
    stt = (
        _nullable_integer(_raw_column(frame, "STT"))
        if stt_column is not None
        else pd.Series(pd.array([pd.NA] * row_count, dtype="Int64"))
    )
    round_flag = (
        amount_in.gt(0) & amount_in.mod(config.ROUND_UNIT_VND).eq(0)
    ).fillna(False)

    return pd.DataFrame(
        {
            "row_id": [
                f"{cohort}|{source_path.name}|{int(row_number):06d}"
                for row_number in source_rows
            ],
            "cohort": cohort,
            "bank": bank,
            "source_file": source_path_text,
            "source_row": pd.array(source_rows, dtype="Int64"),
            "page_id": page_id,
            "stt": stt,
            "transaction_date": transaction_date,
            "raw_time": raw_time,
            "event_time": event_time,
            "time_source": np.where(event_time.notna(), "observed", "missing"),
            "time_exact": pd.NaT,
            "time_estimated": pd.NaT,
            "channel": "",
            "time_flag": "",
            "gap_rows": pd.array([pd.NA] * row_count, dtype="Int64"),
            "debit_raw": debit_raw,
            "credit_raw": credit_raw,
            "amount_in": amount_in,
            "amount_out": amount_out,
            "amount_net": amount_net,
            "amount_abs": amount_net.abs().astype("Int64"),
            "amount_in_multiple_1000": round_flag.astype(bool),
        }
    )


def _bank_from_filename(path):
    return Path(path).name.split("-", 1)[0]


def _relative_path(path):
    try:
        return Path(path).resolve().relative_to(config.ROOT).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _read_vcb_cohort():
    if not config.VCB_TIMED_PATH.is_file():
        raise FileNotFoundError(f"VCB timing table not found: {config.VCB_TIMED_PATH}")

    timed = read_csv_strings(config.VCB_TIMED_PATH)
    timed["day_key"] = pd.to_numeric(timed["day"], errors="raise").astype("int64")
    timed["stt"] = pd.to_numeric(timed["STT"], errors="raise").astype("Int64")
    timed_amount = pd.Series(
        pd.array(timed["amount"].map(parse_vnd), dtype="Int64"),
        index=timed.index,
    )

    raw_frames = []
    vcb_files = []
    patterns = (
        "Vietcombank-0011001932418-20240913-20240913_parsed_*.csv",
        "Vietcombank-0011001932418-20240914-20240914_parsed_*.csv",
    )
    for pattern in patterns:
        files = sorted(config.VCB_EXTRACTED_DIR.glob(pattern))
        if not files:
            raise FileNotFoundError(
                f"No VCB parsed CSVs found for pattern {pattern!r} in "
                f"{config.VCB_EXTRACTED_DIR}"
            )
        vcb_files.extend(files)
        day_key = int(pattern.split("-")[2])
        for path in files:
            raw = read_csv_strings(path)
            standardized = standardize_raw_frame(
                raw,
                cohort="A",
                bank="Vietcombank",
                source_file=_relative_path(path),
            )
            standardized["day_key"] = day_key
            raw_frames.append(standardized)

    raw = pd.concat(raw_frames, ignore_index=True)
    if raw.duplicated(["day_key", "stt"]).any():
        raise ValueError("VCB extracted files contain duplicate (day, STT) keys")
    if timed.duplicated(["day_key", "stt"]).any():
        raise ValueError("vcb_timed.csv contains duplicate (day, STT) keys")

    timed_columns = [
        "day_key",
        "stt",
        "row_id",
        "amount",
        "channel",
        "time_source",
        "flag",
        "t_exact",
        "t_est",
        "gap_rows",
    ]
    joined = raw.merge(
        timed[timed_columns],
        on=["day_key", "stt"],
        how="left",
        validate="one_to_one",
        indicator=True,
    )
    unmatched = int(joined["_merge"].ne("both").sum())
    if unmatched:
        raise ValueError(f"{unmatched:,} VCB extracted rows do not match vcb_timed.csv")
    if len(joined) != len(timed):
        raise ValueError(
            f"VCB row count differs: extracted={len(joined):,}, timed={len(timed):,}"
        )

    timed_amount = pd.Series(
        pd.array(joined["amount"].map(parse_vnd), dtype="Int64"),
        index=joined.index,
    )
    amount_mismatch = (
        joined["amount_in"].fillna(-1).astype("int64")
        != timed_amount.fillna(-1).astype("int64")
    )
    if amount_mismatch.any():
        raise ValueError(
            f"{int(amount_mismatch.sum()):,} VCB CreditAmount values disagree "
            "with vcb_timed.csv amount"
        )

    joined["row_id"] = joined["row_id_y"]
    joined["event_time"] = pd.to_datetime(joined["t_est"], errors="coerce")
    joined["time_exact"] = pd.to_datetime(joined["t_exact"], errors="coerce")
    joined["time_estimated"] = joined["event_time"]
    joined["time_source"] = joined["time_source_y"]
    joined["channel"] = joined["channel_y"]
    joined["time_flag"] = joined["flag"]
    joined["gap_rows"] = _nullable_integer(joined["gap_rows_y"])
    joined["transaction_date"] = pd.to_datetime(
        joined["transaction_date"], errors="coerce"
    )
    joined.drop(
        columns=[
            "_merge",
            "day_key",
            "amount",
            "channel_x",
            "channel_y",
            "time_source_x",
            "time_source_y",
            "flag",
            "t_exact",
            "t_est",
            "gap_rows_x",
            "gap_rows_y",
            "row_id_x",
            "row_id_y",
        ],
        inplace=True,
    )
    return joined, vcb_files


def build_analysis_table(validate_expected=True):
    vcb_frame, vcb_files = _read_vcb_cohort()
    frames = [vcb_frame]

    b1_files = sorted(config.B1_EXTRACTED_DIR.glob("*_parsed_*.csv"))
    c_files = sorted(config.GROUP_C_DIR.glob("*_parsed_*.csv"))
    if not b1_files:
        raise FileNotFoundError(f"No B1 parsed CSVs found in {config.B1_EXTRACTED_DIR}")
    if not c_files:
        raise FileNotFoundError(f"No Group C parsed CSVs found in {config.GROUP_C_DIR}")

    for cohort, files in (("B1", b1_files), ("C", c_files)):
        for path in files:
            raw = read_csv_strings(path)
            frames.append(
                standardize_raw_frame(
                    raw,
                    cohort=cohort,
                    bank=_bank_from_filename(path),
                    source_file=_relative_path(path),
                )
            )

    table = pd.concat(frames, ignore_index=True)
    if table["row_id"].duplicated().any():
        duplicates = int(table["row_id"].duplicated().sum())
        raise ValueError(f"Analysis table has {duplicates:,} duplicate row_id values")
    if table["transaction_date"].isna().any():
        bad = int(table["transaction_date"].isna().sum())
        raise ValueError(f"Analysis table has {bad:,} rows without a parseable date")

    counts = table.groupby("cohort", sort=False).size().to_dict()
    if validate_expected:
        for cohort, expected in config.EXPECTED_COHORT_ROWS.items():
            actual = int(counts.get(cohort, 0))
            check_row_count(
                table[table["cohort"].eq(cohort)],
                expected,
                label=f"cohort {cohort}",
            )
        check_row_count(table, config.EXPECTED_ANALYSIS_ROWS, "analysis table")
    return table, counts, b1_files, c_files, vcb_files


def load_analysis_table(path=None, check_expected=True):
    path = Path(path or config.ANALYSIS_TABLE_PATH)
    if not path.is_file():
        raise FileNotFoundError(
            f"Analysis table not found: {path}. Run 00_build_analysis_table.py first."
        )
    table = pd.read_csv(
        path,
        encoding="utf-8-sig",
        low_memory=False,
    )
    for column in ("transaction_date", "event_time", "time_exact", "time_estimated"):
        table[column] = pd.to_datetime(
            table[column],
            format="mixed",
            errors="coerce",
        )
    if check_expected:
        check_row_count(table, config.EXPECTED_ANALYSIS_ROWS, "analysis table")
    return table


def save_table(frame, stem, description="", output_dir=None):
    output_dir = Path(output_dir or config.TABLES_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    if not stem.startswith("t3_"):
        raise ValueError("Table output names must start with 't3_'")
    csv_path = output_dir / f"{stem}.csv"
    md_path = output_dir / f"{stem}.md"
    frame.to_csv(csv_path, index=False, encoding="utf-8-sig")

    preview = frame.head(50)
    lines = [f"# {stem}", "", description, "", f"Rows: {len(frame):,}", ""]
    if frame.empty:
        lines.append("_No rows._")
    else:
        headers = [str(column) for column in preview.columns]
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        for row in preview.itertuples(index=False, name=None):
            values = []
            for value in row:
                if pd.isna(value):
                    rendered = ""
                elif isinstance(value, (float, np.floating)):
                    rendered = f"{value:.6g}"
                else:
                    rendered = str(value)
                values.append(rendered.replace("|", "\\|").replace("\n", " "))
            lines.append("| " + " | ".join(values) + " |")
        if len(frame) > len(preview):
            lines.extend(["", f"_Preview shows first {len(preview)} rows; see CSV for all rows._"])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path, md_path


def write_run_metadata(counts, b1_files, c_files, vcb_files):
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python": __import__("sys").version.split()[0],
        "pandas": pd.__version__,
        "numpy": np.__version__,
        "random_seed": config.RANDOM_SEED,
        "round_unit_vnd": config.ROUND_UNIT_VND,
        "bootstrap_resamples": config.BOOTSTRAP_RESAMPLES,
        "bootstrap_max_sample": config.BOOTSTRAP_MAX_SAMPLE,
        "cohort_rows": {key: int(value) for key, value in counts.items()},
        "analysis_table_rows": int(sum(counts.values())),
        "inputs": {
            "vcb_timed": {
                "path": _relative_path(config.VCB_TIMED_PATH),
                "bytes": config.VCB_TIMED_PATH.stat().st_size,
            },
            "vcb_extracted_files": [
                {"path": _relative_path(path), "bytes": path.stat().st_size}
                for path in vcb_files
            ],
            "b1_files": [
                {"path": _relative_path(path), "bytes": path.stat().st_size}
                for path in b1_files
            ],
            "group_c_files": [
                {"path": _relative_path(path), "bytes": path.stat().st_size}
                for path in c_files
            ],
        },
    }
    config.RUN_METADATA_PATH.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return config.RUN_METADATA_PATH
