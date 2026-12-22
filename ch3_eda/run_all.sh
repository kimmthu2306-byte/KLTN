#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PYTHON="${PYTHON:-python}"

cd "$ROOT_DIR"
export PYTHONHASHSEED=42
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p "$SCRIPT_DIR/outputs/logs" "$SCRIPT_DIR/outputs/tables" "$SCRIPT_DIR/outputs/figures"

run_step() {
  local module="$1"
  local name="${module##*.}"
  echo "=== $module ==="
  "$PYTHON" -m "$module" 2>&1 | tee "$SCRIPT_DIR/outputs/logs/${name}.log"
}

run_step ch3_eda.00_build_analysis_table
run_step ch3_eda.31_amount_distribution
run_step ch3_eda.32_time_patterns
run_step ch3_eda.33_channels
run_step ch3_eda.34_concentration
run_step ch3_eda.35_benford
run_step ch3_eda.36_bank_comparison
