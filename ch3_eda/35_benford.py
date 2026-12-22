import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

from ch3_eda.utils.io import load_analysis_table, save_table
from ch3_eda.utils.plotting import save_figure, setup_style
from ch3_eda.utils.stats import benford_counts, positive_finite


COHORTS = ("A", "B1", "C")
TOP_AMOUNT_COUNT = 12
MAGNITUDE_BANDS = (
    ("under_10000", "< 10.000 VND", 0, 10_000),
    ("10000_99999", "10.000–99.999 VND", 10_000, 100_000),
    ("100000_999999", "100.000–999.999 VND", 100_000, 1_000_000),
    ("1000000_9999999", "1.000.000–9.999.999 VND", 1_000_000, 10_000_000),
    ("10000000_plus", "≥ 10.000.000 VND", 10_000_000, None),
)


def most_common_amounts(table):
    rows = []
    for cohort in COHORTS:
        amounts = positive_finite(table.loc[table["cohort"].eq(cohort), "amount_in"])
        if amounts.size == 0:
            continue
        frequencies = (
            pd.Series(amounts)
            .value_counts()
            .rename_axis("amount_vnd")
            .reset_index(name="transaction_n")
            .sort_values(
                ["transaction_n", "amount_vnd"],
                ascending=[False, True],
                kind="stable",
            )
            .head(TOP_AMOUNT_COUNT)
        )
        cumulative_n = 0
        for amount, count in frequencies.itertuples(index=False, name=None):
            cumulative_n += int(count)
            rows.append(
                {
                    "cohort": cohort,
                    "amount_vnd": int(amount),
                    "transaction_n": int(count),
                    "share_pct": float(count / amounts.size * 100),
                    "cumulative_share_pct": float(cumulative_n / amounts.size * 100),
                }
            )
    return pd.DataFrame(rows)


def nonround_benford_tables(table):
    summary_rows = []
    digit_rows = []
    for cohort in COHORTS:
        amounts = positive_finite(table.loc[table["cohort"].eq(cohort), "amount_in"])
        if amounts.size == 0:
            continue
        full = benford_counts(amounts)
        subset = benford_counts(amounts[np.remainder(amounts, 1_000) != 0])
        full_chi_per_n = full["chi_square"] / full["n"]
        subset_chi_per_n = subset["chi_square"] / subset["n"]
        summary_rows.append(
            {
                "cohort": cohort,
                "n_positive_incoming": full["n"],
                "n_nonround_vnd": subset["n"],
                "nonround_share_pct": float(subset["n"] / full["n"] * 100),
                "chi_square_df8": subset["chi_square"],
                "chi_square_per_n": subset_chi_per_n,
                "chi_square_p_value": subset["p_value"],
                "full_chi_square_df8": full["chi_square"],
                "full_chi_square_per_n": full_chi_per_n,
                "chi_square_per_n_reduction_pct": float(
                    (1 - subset_chi_per_n / full_chi_per_n) * 100
                ),
            }
        )
        for index, digit in enumerate(subset["digits"]):
            digit_rows.append(
                {
                    "cohort": cohort,
                    "n_nonround_vnd": subset["n"],
                    "first_digit": int(digit),
                    "observed_n": int(subset["counts"][index]),
                    "observed_share": float(
                        subset["counts"][index] / subset["n"]
                    ),
                    "benford_expected_share": float(subset["expected_share"][index]),
                    "benford_expected_n": float(subset["expected_counts"][index]),
                }
            )
    return pd.DataFrame(summary_rows), pd.DataFrame(digit_rows)


def benford_by_magnitude(table):
    rows = []
    for cohort in COHORTS:
        amounts = positive_finite(table.loc[table["cohort"].eq(cohort), "amount_in"])
        for _band_id, band_label, lower, upper in MAGNITUDE_BANDS:
            in_band = amounts >= lower
            if upper is not None:
                in_band &= amounts < upper
            result = benford_counts(amounts[in_band])
            if result["n"] == 0:
                continue
            for index, digit in enumerate(result["digits"]):
                rows.append(
                    {
                        "cohort": cohort,
                        "magnitude_range": band_label,
                        "n_transactions": result["n"],
                        "first_digit": int(digit),
                        "observed_n": int(result["counts"][index]),
                        "observed_share": float(
                            result["counts"][index] / result["n"]
                        ),
                        "benford_expected_share": float(
                            result["expected_share"][index]
                        ),
                    }
                )
    return pd.DataFrame(rows)


def percent_tick(value, _position):
    return f"{value:.1f}%".replace(".", ",")


def main():
    table = load_analysis_table()
    digit_rows = []
    test_rows = []
    for cohort, group in table.groupby("cohort", sort=False):
        result = benford_counts(positive_finite(group["amount_in"]))
        test_rows.append(
            {
                "cohort": cohort,
                "n_positive_incoming": result["n"],
                "chi_square_df8": result["chi_square"],
                "chi_square_p_value": result["p_value"],
            }
        )
        for index, digit in enumerate(result["digits"]):
            digit_rows.append(
                {
                    "cohort": cohort,
                    "first_digit": int(digit),
                    "observed_n": int(result["counts"][index]),
                    "observed_share": float(result["counts"][index] / result["n"])
                    if result["n"]
                    else float("nan"),
                    "benford_expected_share": float(result["expected_share"][index]),
                    "benford_expected_n": float(result["expected_counts"][index]),
                }
            )
    digits = pd.DataFrame(digit_rows)
    tests = pd.DataFrame(test_rows)
    save_table(
        digits,
        "t3_5_benford_digits",
        "First significant digit of positive incoming VND amounts. Benford comparison is descriptive.",
    )
    save_table(
        tests,
        "t3_5_benford_chisquare",
        "Pearson chi-square comparison with Benford expected frequencies; rounding and bounded samples can invalidate the usual test assumptions.",
    )
    common_amounts = most_common_amounts(table)
    save_table(
        common_amounts,
        "t3_9_most_common_amounts",
        "Top 12 exact positive incoming VND amounts per cohort, ranked by transaction count. "
        "Shares use all positive incoming transactions in that cohort; cumulative share "
        "is cumulative across the displayed rows.",
    )
    nonround_summary, nonround_digits = nonround_benford_tables(table)
    save_table(
        nonround_summary,
        "t3_10_benford_nonround_summary",
        "Benford goodness-of-fit for positive incoming amounts not divisible by 1,000 VND. "
        "Chi-square/N is shown alongside the full-sample value because the subset is smaller.",
    )
    save_table(
        nonround_digits,
        "t3_10_benford_nonround_digits",
        "Observed first-digit counts and shares for positive incoming amounts not divisible "
        "by 1,000 VND, compared with Benford expected shares.",
    )
    magnitude_digits = benford_by_magnitude(table)
    save_table(
        magnitude_digits,
        "t3_11_benford_by_magnitude",
        "First-digit shares by amount band. The <10,000 VND band is included so all "
        "positive incoming transactions are represented.",
    )

    setup_style()
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.8), sharey=True)
    digit_positions = np.arange(1, 10)
    bar_width = 0.38
    for ax, cohort in zip(axes, COHORTS):
        group = digits.loc[digits["cohort"].eq(cohort)].sort_values("first_digit")
        ax.bar(
            digit_positions - bar_width / 2,
            group["observed_share"] * 100,
            width=bar_width,
            label="Quan sát",
            color="#1f77b4",
        )
        ax.bar(
            digit_positions + bar_width / 2,
            group["benford_expected_share"] * 100,
            width=bar_width,
            label="Theo Benford",
            color="#ff7f0e",
        )
        ax.set_title(f"Nhóm {cohort}")
        ax.set_xticks(digit_positions)
        ax.set_xlabel("Chữ số đầu tiên")
        ax.set_ylim(0, 40)
        ax.set_yticks(np.arange(0, 41, 5))
        ax.yaxis.set_major_formatter(FuncFormatter(percent_tick))
    axes[0].set_ylabel("Tỷ trọng giao dịch")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.0))
    fig.suptitle("Phân bố chữ số đầu tiên và định luật Benford", y=1.08)
    fig.tight_layout()
    save_figure(
        fig,
        "f3_5",
        "benford_first_digit",
    )
    print(
        f"Benford rows: {len(digits)}; "
        f"common amounts: {len(common_amounts)}; "
        f"non-round subset rows: {len(nonround_digits)}; "
        f"magnitude rows: {len(magnitude_digits)}"
    )


if __name__ == "__main__":
    main()
