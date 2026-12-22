from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"

VCB_TIMED_PATH = DATA_DIR / "processed" / "vcb_timed.csv"
VCB_EXTRACTED_DIR = DATA_DIR / "interim" / "extracted"
B1_EXTRACTED_DIR = DATA_DIR / "interim" / "extracted_b1"
GROUP_C_DIR = DATA_DIR / "raw" / "github"

OUTPUTS_DIR = PACKAGE_DIR / "outputs"
TABLES_DIR = OUTPUTS_DIR / "tables"
FIGURES_DIR = OUTPUTS_DIR / "figures"
LOGS_DIR = OUTPUTS_DIR / "logs"
ANALYSIS_TABLE_PATH = TABLES_DIR / "t3_0_analysis_table.csv"
RUN_METADATA_PATH = LOGS_DIR / "run_metadata.json"

RANDOM_SEED = 42
ROUND_UNIT_VND = 1_000
BOOTSTRAP_RESAMPLES = 300
BOOTSTRAP_MAX_SAMPLE = None

EXPECTED_COHORT_ROWS = {
    "A": 591_514,
    "B1": 63_902,
    "C": 98_967,
}
EXPECTED_ANALYSIS_ROWS = sum(EXPECTED_COHORT_ROWS.values())
