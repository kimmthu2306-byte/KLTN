# Chapter 3 exploratory analysis

This package builds a canonical transaction table from three explicitly separated cohorts:

- **A:** VCB, 13–14 September 2024, joined to `data/processed/vcb_timed.csv`.
- **B1:** the extracted BIDV files and Vietinbank 16 September files in `data/interim/extracted_b1/`.
- **C:** the 11 parsed Agribank/Vietinbank CSVs in `data/raw/github/`.

The output retains the `cohort` and `bank` columns so these sources are not pooled without traceability. Text descriptions and counterparty account strings are excluded from the analysis table. Original debit and credit values are retained separately; `amount_net` is credit minus debit. `amount_in_multiple_1000` is true only for positive incoming amounts exactly divisible by 1,000 VND.

## Setup and run

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In Bash, Git Bash, or WSL:

```bash
PYTHON=.venv/Scripts/python.exe ./ch3_eda/run_all.sh
```

The script runs the builder first, then analyses 31–36. Each step's standard output is saved under `outputs/logs/`; `outputs/logs/run_metadata.json` records versions, seed, input paths/sizes, and cohort counts. Tables are written as CSV and Markdown under `outputs/tables/`; figures use `f3_<number>_...png` names and 300 dpi under `outputs/figures/`.

Run the focused tests from the repository root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s ch3_eda\tests -v
```

## Outputs and interpretation

- `00_build_analysis_table.py`: writes `t3_0_analysis_table.csv` and checks expected row counts and the one-to-one VCB join.
- `31_amount_distribution.py`: incoming amount summaries and exploratory lognormal/gamma/exponential/Pareto fits.
- `37_plot_amount_distribution.py`: optional positive-amount histogram and CCDF using transaction shares per log-spaced bin (not density); emits a stats CSV. It is separate from step 31 and is intentionally not called by `run_all.sh`.
- `38_amount_threshold_shares.py`: standalone inclusive (`>=`) amount-threshold shares for positive incoming transactions, plus counts at 100 million VND. It writes `t3_7_amount_threshold_shares.csv/.md` without overwriting existing files.
- `32_time_patterns.py`: timestamp coverage, hourly and daily patterns. Cohort A uses the estimated timestamp in `vcb_timed.csv`; B1/C use parsed source date and time. Daily counts group by the statement transaction date, not the decoded timestamp date.
- The same script also writes `t3_2_daily_by_event_time`, `t3_2_hourly_all`, and `t3_2_hour_by_date` for positive incoming transactions, grouped by `event_time`.
- `39_event_time_figures.py`: generates a three-panel daily event-time count figure, a stacked cohort-A hourly count figure by F1/F2/interpolation, and continuous hourly series for each cohort. It also produces a same-population cohort-A comparison of statement-date and event-date counts. Outputs are isolated under `outputs/event_time_figures_v1/`; the script refuses to reuse an existing output directory and records input/output SHA-256 hashes. Event markers are not drawn unless an event schedule is available.
- `33_channels.py`: channel counts and incoming totals where a channel field exists (currently cohort A).
- `34_concentration.py`: transaction-level Gini, top-0.1%/top-1%/top-10%/top-20% amount shares, bootstrap intervals, and five-unit Lorenz curves with a 90–100% inset. `t3_4_cohort_gini` reports Gini after pooling positive incoming transactions within each cohort (A, B1, C), not the average of bank-level Ginis.
- `35_benford.py`: first-digit summaries and a descriptive chi-square comparison; `f3_5_benford_first_digit` shows observed and Benford shares as grouped bars in separate A/B1/C panels. It also writes `t3_9_most_common_amounts` (top 12 exact amounts per cohort), `t3_10_benford_nonround_summary` and `t3_10_benford_nonround_digits` (positive amounts not divisible by 1,000 VND), and `t3_11_benford_by_magnitude` (including a `<10,000 VND` band so the magnitude groups cover all positive transactions).
- `36_bank_comparison.py`: descriptive comparison by cohort and bank; no significance tests are performed.
- `40_bank_detail.py`: bank-level incoming-amount ECDF, quantiles and tail thresholds, key and most-common denominations, and optional non-round Benford results. It compares hourly B1 counts only on the shared date (16 September) and daily C counts on the shared dates (10–12 September); Agribank has transaction dates but no raw time-of-day values. The ECDF and temporal figures are written as `f3_6_amount_ecdf_by_bank.png` and `f3_7_bank_temporal_patterns.png`.

Distribution fits and Benford comparisons are exploratory. Amounts are discrete VND values, frequently rounded, and cohorts come from different sources and time windows; these outputs are not by themselves evidence of a generative distribution or fraud.

## Supplemental amount plots

The revised histogram and CCDF can be generated without overwriting the existing `f3_1_amount_distribution.png`:

```powershell
.\.venv\Scripts\python.exe ch3_eda\37_plot_amount_distribution.py `
  --input ch3_eda\outputs\tables\t3_0_analysis_table.csv `
  --group-col cohort --amount-col amount_in `
  --out-prefix ch3_eda\outputs\f3_1
```

The script keeps only positive finite incoming amounts and refuses to overwrite any of its three target files. It writes `f3_1_hist.png` and `f3_1_ccdf.png` under `outputs/figures/`, and `f3_1_stats.csv` under `outputs/tables/`. The histogram normalizes each bin by the number of positive transactions in that cohort; the CCDF reports the share with amount greater than or equal to each x value. The latter is supplemental and does not replace the histogram.

To generate the threshold table:

```powershell
.\.venv\Scripts\python.exe -m ch3_eda.38_amount_threshold_shares
```

The internal stem is `t3_7_amount_threshold_shares` because `t3_3_channels` already exists; the thesis may number this new table according to its final layout.

To generate the event-time figures and date-alignment table:

```powershell
.\.venv\Scripts\python.exe -m ch3_eda.39_event_time_figures
```

The script reads the complete `t3_2` CSV files (not the Markdown previews) and writes
three figures, `t3_8_A_statement_vs_event_date.csv/.md`, and run metadata under
`ch3_eda/outputs/event_time_figures_v1/`. The internal table stem is `t3_8` because
`t3_6_bank_comparison` and `t3_7_amount_threshold_shares` already exist; renumber it
to match the final thesis layout if used as Table 3.6. Event overlays require a
separately verified event schedule and are intentionally not inferred from the data.
