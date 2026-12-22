from ch3_eda import config
from ch3_eda.utils.io import (
    build_analysis_table,
    save_table,
    write_run_metadata,
)


def main():
    config.TABLES_DIR.mkdir(parents=True, exist_ok=True)
    table, counts, b1_files, c_files, vcb_files = build_analysis_table()
    csv_path, md_path = save_table(
        table,
        "t3_0_analysis_table",
        description=(
            "Canonical transaction table. Amounts are retained as incoming/outgoing "
            "and net (incoming minus outgoing); text descriptions are intentionally "
            "excluded from this analysis table."
        ),
    )
    metadata_path = write_run_metadata(counts, b1_files, c_files, vcb_files)
    print(f"Built {len(table):,} rows: {counts}")
    print(f"CSV: {csv_path.relative_to(config.ROOT)}")
    print(f"Markdown: {md_path.relative_to(config.ROOT)}")
    print(f"Metadata: {metadata_path.relative_to(config.ROOT)}")


if __name__ == "__main__":
    main()
