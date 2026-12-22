import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

from ch3_eda.utils.io import load_analysis_table, save_table
from ch3_eda.utils.plotting import save_figure, setup_style
from ch3_eda.utils.stats import benford_counts, positive_finite


COHORTS = ("A", "B1", "C")
PAIRED_BANKS = {
    "B1": ("BIDV", "Vietinbank"),
    "C": ("Agribank", "Vietinbank"),
}
KEY_AMOUNTS = (100_000, 200_000, 500_000, 1_000_000)
BANK_COLORS = {
    ("A", "Vietcombank"): "#1f77b4",
    ("B1", "BIDV"): "#ff7f0e",
    ("B1", "Vietinbank"): "#2ca02c",
    ("C", "Agribank"): "#d62728",
    ("C", "Vietinbank"): "#9467bd",
}


def _amount_value(value):
    value = float(value)
    return int(value) if value.is_integer() else value


def bank_amount_summaries(table):
    summary_rows = []
    threshold_rows = []
    denomination_rows = []
    top_amount_rows = []
    for (cohort, bank), group in table.groupby(["cohort", "bank"], sort=False):
        amounts = positive_finite(group["amount_in"])
        if amounts.size == 0:
            continue
        summary_rows.append(
            {
                "cohort": cohort,
                "bank": bank,
                "positive_incoming_n": int(amounts.size),
                "incoming_mean_vnd": float(np.mean(amounts)),
                "incoming_p50_vnd": float(np.quantile(amounts, 0.50)),
                "incoming_p90_vnd": float(np.quantile(amounts, 0.90)),
                "incoming_p95_vnd": float(np.quantile(amounts, 0.95)),
                "incoming_p99_vnd": float(np.quantile(amounts, 0.99)),
                "incoming_p99_9_vnd": float(np.quantile(amounts, 0.999)),
            }
        )
        for threshold in (10_000_000, 100_000_000):
            count = int(np.count_nonzero(amounts >= threshold))
            threshold_rows.append(
                {
                    "cohort": cohort,
                    "bank": bank,
                    "threshold_vnd": threshold,
                    "transaction_n": count,
                    "share_pct": float(count / amounts.size * 100),
                    "positive_incoming_n": int(amounts.size),
                }
            )
        for amount in KEY_AMOUNTS:
            count = int(np.count_nonzero(amounts == amount))
            denomination_rows.append(
                {
                    "cohort": cohort,
                    "bank": bank,
                    "amount_vnd": amount,
                    "transaction_n": count,
                    "share_pct": float(count / amounts.size * 100),
                    "positive_incoming_n": int(amounts.size),
                }
            )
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
            .head(12)
        )
        cumulative_n = 0
        for amount, count in frequencies.itertuples(index=False, name=None):
            cumulative_n += int(count)
            top_amount_rows.append(
                {
                    "cohort": cohort,
                    "bank": bank,
                    "amount_vnd": _amount_value(amount),
                    "transaction_n": int(count),
                    "share_pct": float(count / amounts.size * 100),
                    "cumulative_share_pct": float(cumulative_n / amounts.size * 100),
                    "positive_incoming_n": int(amounts.size),
                }
            )
    return tuple(
        pd.DataFrame(rows)
        for rows in (
            summary_rows,
            threshold_rows,
            denomination_rows,
            top_amount_rows,
        )
    )


def bank_nonround_benford(table):
    summary_rows = []
    digit_rows = []
    for (cohort, bank), group in table.groupby(["cohort", "bank"], sort=False):
        amounts = positive_finite(group["amount_in"])
        if amounts.size == 0:
            continue
        full = benford_counts(amounts)
        nonround = benford_counts(amounts[np.remainder(amounts, 1_000) != 0])
        summary_rows.append(
            {
                "cohort": cohort,
                "bank": bank,
                "positive_incoming_n": full["n"],
                "round_1000_share_pct": float(
                    np.count_nonzero(np.remainder(amounts, 1_000) == 0)
                    / amounts.size
                    * 100
                ),
                "nonround_incoming_n": nonround["n"],
                "nonround_share_pct": float(nonround["n"] / full["n"] * 100),
                "nonround_chi_square_df8": nonround["chi_square"],
                "nonround_chi_square_per_n": float(
                    nonround["chi_square"] / nonround["n"]
                ),
                "nonround_chi_square_p_value": nonround["p_value"],
            }
        )
        for index, digit in enumerate(nonround["digits"]):
            digit_rows.append(
                {
                    "cohort": cohort,
                    "bank": bank,
                    "nonround_incoming_n": nonround["n"],
                    "first_digit": int(digit),
                    "observed_n": int(nonround["counts"][index]),
                    "observed_share": float(
                        nonround["counts"][index] / nonround["n"]
                    ),
                    "benford_expected_share": float(
                        nonround["expected_share"][index]
                    ),
                }
            )
    return pd.DataFrame(summary_rows), pd.DataFrame(digit_rows)


def bank_temporal_patterns(table):
    rows = []
    for cohort, banks in PAIRED_BANKS.items():
        cohort_frame = table.loc[table["cohort"].eq(cohort)].copy()
        observed_dates = []
        for bank in banks:
            bank_dates = cohort_frame.loc[
                cohort_frame["bank"].eq(bank), "transaction_date"
            ].dropna()
            if bank_dates.empty:
                raise ValueError(f"No transaction dates for {cohort}/{bank}.")
            observed_dates.append(set(bank_dates.dt.date))
        common_dates = sorted(set.intersection(*observed_dates))
        if not common_dates:
            raise ValueError(f"No shared transaction dates for cohort {cohort}.")

        for bank in banks:
            group = cohort_frame.loc[
                cohort_frame["bank"].eq(bank)
                & cohort_frame["transaction_date"].dt.date.isin(common_dates)
            ].copy()
            if cohort == "B1":
                timed = group.dropna(subset=["event_time"])
                if timed.empty:
                    raise ValueError(f"No event timestamps for {cohort}/{bank}.")
                counts = (
                    timed["event_time"].dt.hour.value_counts().reindex(range(24), fill_value=0)
                )
                basis = "hour"
                periods = [(hour, int(counts.loc[hour])) for hour in range(24)]
                denominator = len(timed)
            else:
                counts = (
                    group["transaction_date"]
                    .dt.date.value_counts()
                    .reindex(common_dates, fill_value=0)
                )
                basis = "day"
                periods = [
                    (day.isoformat(), int(counts.loc[day])) for day in common_dates
                ]
                denominator = len(group)
            if "raw_time" in group:
                time_of_day_n = int(
                    group["raw_time"]
                    .astype("string")
                    .str.strip()
                    .ne("")
                    .fillna(False)
                    .sum()
                )
            else:
                time_of_day_n = int(group["event_time"].notna().sum())
            for period, count in periods:
                rows.append(
                    {
                        "cohort": cohort,
                        "bank": bank,
                        "time_basis": basis,
                        "period": period,
                        "transaction_n": count,
                        "share_pct": float(count / denominator * 100),
                        "window_start": common_dates[0].isoformat(),
                        "window_end": common_dates[-1].isoformat(),
                        "shared_dates_n": len(common_dates),
                        "window_transactions_n": int(len(group)),
                        "window_time_of_day_n": time_of_day_n,
                    }
                )
    return pd.DataFrame(rows)


def _percent_tick(value, _position):
    return f"{value:.1f}%".replace(".", ",")


def _fraction_percent_tick(value, _position):
    return f"{value * 100:.1f}%".replace(".", ",")


def plot_bank_ecdf(table):
    setup_style()
    fig, ax = plt.subplots(figsize=(10, 6))
    for (cohort, bank), group in table.groupby(["cohort", "bank"], sort=False):
        amounts = positive_finite(group["amount_in"])
        values, counts = np.unique(amounts, return_counts=True)
        cumulative = np.cumsum(counts) / amounts.size
        ax.step(
            values,
            cumulative,
            where="post",
            label=f"{cohort} — {bank}",
            color=BANK_COLORS.get((cohort, bank)),
            linewidth=1.8,
        )
    ax.set_xscale("log")
    ax.set_ylim(0, 1)
    ax.yaxis.set_major_formatter(FuncFormatter(_fraction_percent_tick))
    ax.set_xlabel("Số tiền vào (VND, thang logarit)")
    ax.set_ylabel("Tỷ lệ tích lũy giao dịch")
    ax.set_title("Phân phối tích lũy số tiền vào theo ngân hàng")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=3, fontsize=8)
    fig.tight_layout()
    save_figure(fig, "f3_6", "amount_ecdf_by_bank")


def plot_bank_temporal_patterns(temporal):
    setup_style()
    fig, axes = plt.subplots(1, 2, figsize=(12, 5), sharey=True)
    for ax, cohort in zip(axes, ("B1", "C")):
        cohort_rows = temporal.loc[temporal["cohort"].eq(cohort)]
        for bank in PAIRED_BANKS[cohort]:
            group = cohort_rows.loc[cohort_rows["bank"].eq(bank)]
            color = {
                "BIDV": "#1f77b4",
                "Vietinbank": "#ff7f0e",
                "Agribank": "#2ca02c",
            }[bank]
            if cohort == "B1":
                x = pd.to_numeric(group["period"]).to_numpy()
                labels = [str(hour) for hour in range(24)]
                title = (
                    f"B1 — theo giờ, ngày {group['window_start'].iloc[0]}"
                )
                ax.set_xticks(range(0, 24, 2))
                ax.set_xlabel("Giờ trong ngày")
            else:
                labels = group["period"].tolist()
                x = np.arange(len(labels))
                title = (
                    f"C — theo ngày, {group['window_start'].iloc[0]} đến "
                    f"{group['window_end'].iloc[0]}"
                )
                ax.set_xticks(x, labels, rotation=30, ha="right")
                ax.set_xlabel("Ngày giao dịch")
            ax.plot(
                x,
                group["share_pct"],
                marker="o",
                markersize=3,
                label=bank,
                color=color,
            )
            ax.set_title(title)
        ax.yaxis.set_major_formatter(FuncFormatter(_percent_tick))
        ax.grid(axis="y")
        ax.legend(title="Ngân hàng")
    axes[0].set_ylabel("Tỷ trọng giao dịch trong cửa sổ chung")
    fig.suptitle("Nhịp giao dịch theo ngân hàng trong các ngày chung", y=1.02)
    fig.tight_layout()
    save_figure(fig, "f3_7", "bank_temporal_patterns")


def main():
    table = load_analysis_table()
    (
        amount_summary,
        threshold_shares,
        denominations,
        common_amounts,
    ) = bank_amount_summaries(table)
    save_table(
        amount_summary,
        "t3_12_bank_amount_quantiles",
        "Positive incoming amount summaries by cohort and bank. Quantiles and means "
        "use positive incoming transactions as the population.",
    )
    save_table(
        threshold_shares,
        "t3_13_bank_threshold_shares",
        "Counts and shares of positive incoming transactions at inclusive amount "
        "thresholds (>= 10 million and >= 100 million VND).",
    )
    save_table(
        denominations,
        "t3_14_bank_key_denominations",
        "Exact counts and shares at the four specified positive incoming VND "
        "denominations, with each bank's positive incoming count as denominator.",
    )
    save_table(
        common_amounts,
        "t3_14_bank_most_common_amounts",
        "Top 12 exact positive incoming VND amounts by transaction count for each "
        "bank; shares use all positive incoming transactions in that bank.",
    )
    nonround_summary, nonround_digits = bank_nonround_benford(table)
    save_table(
        nonround_summary,
        "t3_15_bank_nonround_benford_summary",
        "Bank-level rounded-amount shares and Benford goodness-of-fit among positive "
        "incoming amounts not divisible by 1,000 VND.",
    )
    save_table(
        nonround_digits,
        "t3_15_bank_nonround_benford_digits",
        "Observed first-digit counts and shares for each bank's positive incoming "
        "amounts not divisible by 1,000 VND.",
    )
    temporal = bank_temporal_patterns(table)
    save_table(
        temporal,
        "t3_16_bank_temporal_patterns",
        "Normalized transaction counts over each pair's shared transaction-date "
        "window. B1 uses hourly counts on its one shared date; C uses daily counts "
        "because Agribank has transaction dates but no raw time-of-day values.",
    )
    plot_bank_ecdf(table)
    plot_bank_temporal_patterns(temporal)
    print(
        f"Bank groups: {len(amount_summary)}; temporal rows: {len(temporal)}; "
        f"non-round Benford rows: {len(nonround_digits)}"
    )


if __name__ == "__main__":
    main()
