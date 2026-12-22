# Inventory artifacts outside the current pipeline DAG

## Scope and method

This is a static inventory of files under `data/processed/`, `reports/`,
`outputs/`, and `ch3_eda/outputs/` that are not produced by a current DAG step.
It excludes `.git/`, dependency/virtual-environment directories, `archive/`,
`tests/`, and `thesis/`. No project scripts or tests were run. A search miss is
not proof that an artifact is unused; items without a verified producer or
consumer are explicitly marked **CHƯA XÁC ĐỊNH**.

Classification:

- **LEGACY**: explicitly versioned as an older branch or superseded output.
- **OUT-OF-DAG**: a producer is known, but is not part of the current DAG.
- **CHƯA XÁC ĐỊNH**: no confirmed producer/consumer or current-vs-legacy status.
- Files listed in the Phase 2 step outputs are not repeated here.

## `data/processed/`

No unassigned files were found in this directory:

| File | Current owner |
|---|---|
| `data/processed/vcb_timed.csv` | D2 |
| `data/processed/row_content_id.csv` | D6 |

## `reports/`

### Out-of-DAG or unassigned report files

| Path | Producer/source | Classification and note |
|---|---|---|
| `reports/accuracy/accuracy_summary.txt` | `src/validate/accuracy.py` | OUT-OF-DAG; validation/annotation workflow is not in the current DAG. |
| `reports/labeling_v3_summary.md` | **CHƯA XÁC ĐỊNH** | No matching output contract found in the current step set. |
| `reports/ch4/b1_mask_interp_v4_summary.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/b1_missing_time_diagnosis.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/channel_definitions.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/dev_holdout_shared_norms.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/environment_for_embedding.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/part_a_checks.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/time_unit_audit.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/ch4/vcb_window_diagnosis.md` | **CHƯA XÁC ĐỊNH** (analysis note) | Documentation, not a declared step output. |
| `reports/coverage/assign_time_log.txt` | **CHƯA XÁC ĐỊNH** | Historical log; producer/run command not confirmed. |
| `reports/coverage/holdout_interp.txt` | **CHƯA XÁC ĐỊNH** | A diagnostic with stdout-only code; provenance/version not confirmed. |
| `reports/coverage/time_coverage.txt` | **CHƯA XÁC ĐỊNH** | Historical diagnostic; producer/run command not confirmed. |
| `reports/coverage/vcb_24_30_check.txt` | **CHƯA XÁC ĐỊNH** | Historical diagnostic; producer/run command not confirmed. |
| `reports/coverage/vcb_stt_check.tx` | **CHƯA XÁC ĐỊNH** | Historical diagnostic; producer/run command not confirmed; `.tx` extension retained as found. |
| `reports/coverage_b1/01_file_summary.csv` through `06_daily_totals.csv`, `07_stt_time_order.csv`, `08_stt_time_missing.csv`, `09_pdf_page_coverage.csv`, `clean_all.csv`, `vietin_overlap_candidates.csv`, `vietin_overlap_summary.csv` | Likely profiling of B1 extraction; exact invocation not verified | OUT-OF-DAG; branch/current status unresolved. Do not treat as D1 outputs. |
| `reports/coverage_b1_vietin_17_candidate/01_file_summary.csv` through `09_pdf_page_coverage.csv`, `clean_all.csv` | Candidate Vietinbank 17/09 branch; exact invocation not verified | OUT-OF-DAG; candidate branch, current inclusion unresolved. |
| `reports/coverage_vcb_66/01_file_summary.csv` through `06_daily_totals.csv`, `09_pdf_page_coverage.csv`, `10_text_length_summary.csv`, `11_amount_distribution.csv`, `clean_all.csv` | Likely profiling of a 66-file VCB input set; exact invocation not verified | OUT-OF-DAG; branch/current status unresolved. |
| `reports/labeling/holdout_v3_adjudication.json` | **CHƯA XÁC ĐỊNH** | Not a declared C7 output; may be adjudication provenance. |
| `reports/labeling/holdout_v3_evaluation.md` | **CHƯA XÁC ĐỊNH** | Not a declared output of C8–C10; current report lineage unresolved. |
| `reports/labeling/holdout_v3_preflight.json` | **CHƯA XÁC ĐỊNH** | Preflight artifact; no DAG producer. |
| `reports/labeling/holdout_v3_preflight.md` | **CHƯA XÁC ĐỊNH** | Preflight artifact; no DAG producer. |
| `reports/labeling/holdout_v3_regex_gate.md` | **CHƯA XÁC ĐỊNH** | The mismatch is also recorded in run metadata; authority/approval status unresolved. |

The following are declared current outputs and are intentionally not classified
as orphans: `reports/contents/unique_contents.csv` (D6),
`reports/coverage/01_file_summary.csv`–`06_daily_totals.csv` (D1),
`reports/coverage/zero_amount_rows.csv` (D4),
`reports/labeling_tfidf_baseline_v1.md` (D11),
`reports/org_rule_precision.json/.md` (D16),
`reports/labeling/holdout_v3_sampling.md` (C6), and
`reports/labeling/summary_v1/` (C11). `reports/coverage/clean_all.csv` is
currently missing, so D1 is BLOCKED-PARTIAL rather than an orphan.

## `outputs/`

### Chapter 4 artifacts not owned by a current DAG step

| Path | Producer/source | Classification and note |
|---|---|---|
| `outputs/ch4/4_1/f4_1_channel_share_by_hour.png` | No source reference found in `src/` or `ch3_eda/` | CHƯA XÁC ĐỊNH. |
| `outputs/ch4/4_1/f4_1_hourly_time_density.png` | No source reference found in `src/` or `ch3_eda/` | CHƯA XÁC ĐỊNH. |
| `outputs/ch4/4_1/t4_1_channel_share_by_hour.csv` | No source reference found in `src/` or `ch3_eda/` | CHƯA XÁC ĐỊNH. |
| `outputs/ch4/4_1/t4_1_cohort_sources.csv` | No source reference found in `src/` or `ch3_eda/` | CHƯA XÁC ĐỊNH. |
| `outputs/ch4/4_1/t4_1_hourly_time_density.csv` | No source reference found in `src/` or `ch3_eda/` | CHƯA XÁC ĐỊNH. |
| `outputs/ch4/4_1/t4_1_time_source_by_channel_summary.csv` | No source reference found in `src/` or `ch3_eda/` | CHƯA XÁC ĐỊNH. |
| `outputs/ch4/4_2/channel_profile_v1/` (`t4_2_channel_amount_profile.csv/.md`, `t4_2_channel_hourly_counts.csv/.md`, `t4_2_channel_time_source.csv/.md`, `t4_2_khac_opening_tokens.csv/.md`, `t4_2_channel_profile_summary.md`, `f4_2_channel_hourly_counts.png`, `f4_2_channel_row_amount_share.png`, `run_metadata.json`) | No producer reference found in current `src/`/`ch3_eda/` source search | CHƯA XÁC ĐỊNH; `v1` makes this a legacy candidate, not enough evidence to classify definitively. |
| `outputs/ch4/4_2/16_b1_order_check/` | `src/16_b1_order_check.py`, earlier output path | LEGACY; current DAG uses `16_b1_order_check_v2/`. |
| `outputs/ch4/4_2/17_build_series/` | `src/17_build_series.py`, earlier output path | LEGACY; current DAG uses `17_build_series_v2/`. |
| `outputs/ch4/4_2/18_b1_mask_interp_v2_filter_sensitivity/` | `src/18_b1_mask_interp.py`, older parameter/output branch | LEGACY; current DAG keeps v4 filter-sensitivity and jitter outputs. |

Current declared Chapter 4 output directories such as
`outputs/ch4/4_2/16_b1_order_check_v2/`,
`outputs/ch4/4_2/17_build_series_v2/`,
`outputs/ch4/4_2/18_b1_mask_interp_v4_filter_sensitivity/`,
`outputs/ch4/4_2/18_b1_mask_interp_v4_jitter/`, and
`outputs/ch4/4_2/analysis_bundle_v3/` are not orphans.

### Labeling artifacts not owned by a current DAG step

| Path | Producer/source | Classification and note |
|---|---|---|
| `outputs/labeling/cross_validation/grouped/v1/{cv_grouped.json,cv_grouped.md,oof_grouped.csv,oof_plain.csv}` | Grouped-CV v1 branch | LEGACY; current table step is D12 `cv_grouped_v2/`. |
| `outputs/labeling/holdout/baseline_v1/{holdout_metrics.json,holdout_predictions.csv,holdout_result.md}` | Baseline v1 branch | LEGACY; current DAG uses `outputs/holdout_v3_result_v1/`. |
| `outputs/labeling/holdout/sensitivity_v1/{excluded_shared_norm_rows.csv,holdout_sensitivity.md,holdout_sensitivity_by_class.csv,holdout_sensitivity_summary.csv,run_metadata.json}` | `src/ch4_holdout_sensitivity.py` branch | LEGACY/out-of-scope; not `src/13_sensitivity.py` (D17). |
| `outputs/labeling/hybrid_org_rule/v1/{hybrid_metrics.json,hybrid_predictions.csv,hybrid_result.md}` | Hybrid v1 branch | LEGACY; current DAG uses hybrid v3. |
| `outputs/labeling/paired_bootstrap/v1/{paired_result.json,paired_result.md}` | Paired v1 branch | LEGACY; current table step is D13 `paired_v2/`. |
| `outputs/labeling/holdout/v3_adjudication_check/{adjudication_check.json,adjudication_check.md,adjudication_log.json,changed_rows.csv,run_metadata.json}` | **CHƯA XÁC ĐỊNH** | Not a declared C7 output. |
| `outputs/holdout_v3_adjudication_check/` | Junction alias to `outputs/labeling/holdout/v3_adjudication_check/` | Same physical bundle as the preceding row, not an independent copy; neither path is declared by a current step. |

The `outputs/labeling/*/v1/` items above are classified as legacy by version/path
and are not to be regenerated. Four nested v2/v3 directories are the physical
targets of current Windows junctions used by D12, D13, C8/C9, and C10; they are
not independent copies. Audit evidence and the full 24-file mapping are
recorded in [`PIPELINE_REPORT.md`](./PIPELINE_REPORT.md#junction-targets).
The `v3_adjudication_check` root path is likewise only a junction alias to its
nested target. Its producer/history and whether the nested bundle is still
needed remain **CHƯA XÁC ĐỊNH**.

`outputs/holdout_v3_result_v1/run_metadata.json` is a separate unresolved
provenance input (X14) consumed by C10, not a declared C8 output. Its producer
is **CHƯA XÁC ĐỊNH**; it is therefore not classified as an orphan bundle here,
but must remain an explicit external-input gate until its lineage is confirmed.

## `ch3_eda/outputs/`

The current table and figure files, including
`ch3_eda/outputs/tables/f3_1_stats.csv`, are owned by E0–E10. E9 owns the
`event_time_figures_v1/` subtree. `ch3_eda/outputs/logs/run_metadata.json` is the
declared E0 metadata output.

The following seven module `.log` files under `ch3_eda/outputs/logs/` are not
outputs of the individual E0–E10 commands. They were created by the existing
`ch3_eda/run_all.sh` orchestration path, which the new runner is explicitly not
to call:

- `00_build_analysis_table.log`
- `31_amount_distribution.log`
- `32_time_patterns.log`
- `33_channels.log`
- `34_concentration.log`
- `35_benford.log`
- `36_bank_comparison.log`

Classification: OUT-OF-DAG historical orchestration logs; do not use as step
outputs for skip decisions.

## Questions requiring owner confirmation

1. What generated the six unowned Chapter 4 files in `outputs/ch4/4_1/`, and are
   they current outputs of a script/notebook not included in the current DAG?
2. Is `outputs/ch4/4_2/channel_profile_v1/` an intentionally retained legacy
   branch or a current analysis that needs a step in the DAG?
3. Should `reports/coverage_b1_vietin_17_candidate/` and its matching candidate
   extraction folder remain excluded from the current DAG?
4. The 24 v2/v3 file pairs are `JUNCTION-SAME-TARGET`, not evidence of
   independent copies: `cv_grouped_v2` points to
   `outputs/labeling/cross_validation/grouped/v2`, `paired_v2` points to
   `outputs/labeling/paired_bootstrap/v2`,
   `outputs/holdout_v3_result_v1` points to
   `outputs/labeling/holdout/v3_result_v1`, and
   `outputs/hybrid_v3_result_v1` points to
   `outputs/labeling/hybrid_org_rule/v3_result_v1`. Confirm whether these four
   current-output junction aliases are intentional. The additional
   `outputs/holdout_v3_adjudication_check` junction points to the one physical
   nested bundle `outputs/labeling/holdout/v3_adjudication_check`; neither path
   is declared by C7 or another current step. Its producer, review history, and
   whether the bundle should be retained are **CHƯA XÁC ĐỊNH**. The other
   top-level v1 junction aliases are legacy and listed with targets/owners in
   [`PIPELINE_REPORT.md`](./PIPELINE_REPORT.md#all-project-links).
5. Are `reports/coverage_b1/`, `reports/coverage_vcb_66/`, and the standalone
   reports under `reports/ch4/` still required for the thesis, or can they be
   classified as historical/out-of-scope? No files are changed by this report.
