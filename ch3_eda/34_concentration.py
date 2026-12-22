import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

from ch3_eda import config
from ch3_eda.utils.io import load_analysis_table, save_table
from ch3_eda.utils.plotting import save_figure, setup_style
from ch3_eda.utils.stats import bootstrap_ci, gini, lorenz, positive_finite


def top_amount_share(sorted_amounts, fraction):
    count = max(1, int(np.ceil(sorted_amounts.size * fraction)))
    return float(sorted_amounts[-count:].sum() / sorted_amounts.sum())


def cohort_gini_summary(table):
    rows = []
    for cohort, group in table.groupby("cohort", sort=False):
        amounts = positive_finite(group["amount_in"])
        if amounts.size == 0:
            continue
        rows.append(
            {
                "cohort": cohort,
                "positive_incoming_n": int(amounts.size),
                "incoming_total_vnd": float(amounts.sum()),
                "gini": gini(amounts),
            }
        )
    return pd.DataFrame(rows)


def main():
    table = load_analysis_table()
    summaries = []
    curves = []
    for index, ((cohort, bank), group) in enumerate(
        table.groupby(["cohort", "bank"], sort=False), start=0
    ):
        amounts = positive_finite(group["amount_in"])
        if amounts.size == 0:
            continue
        _, lower, upper = bootstrap_ci(
            amounts,
            gini,
            n_resamples=config.BOOTSTRAP_RESAMPLES,
            seed=config.RANDOM_SEED + index,
            max_sample=config.BOOTSTRAP_MAX_SAMPLE,
        )
        point = gini(amounts)
        ordered = np.sort(amounts)
        total = ordered.sum()
        population_share, value_share = lorenz(ordered)
        summaries.append(
            {
                "cohort": cohort,
                "bank": bank,
                "positive_incoming_n": int(amounts.size),
                "incoming_total_vnd": float(total),
                "gini": point,
                "gini_ci95_low": lower,
                "gini_ci95_high": upper,
                "top_0_1pct_amount_share": top_amount_share(ordered, 0.001),
                "top_1pct_amount_share": top_amount_share(ordered, 0.01),
                "top_10pct_amount_share": top_amount_share(ordered, 0.10),
                "top_20pct_amount_share": top_amount_share(ordered, 0.20),
            }
        )
        for population, value in zip(population_share, value_share):
            curves.append(
                {
                    "cohort": cohort,
                    "bank": bank,
                    "population_share": population,
                    "amount_share": value,
                }
            )
    summary = pd.DataFrame(summaries)
    curve_table = pd.DataFrame(curves)
    save_table(
        summary,
        "t3_4_concentration",
        "Concentration of positive incoming amounts per transaction. Bootstrap resamples the full group with a fixed seed.",
    )
    save_table(curve_table, "t3_4_lorenz_points", "Lorenz-curve points for positive incoming amounts.")
    cohort_summary = cohort_gini_summary(table)
    save_table(
        cohort_summary,
        "t3_4_cohort_gini",
        "Gini calculated from all positive incoming transactions pooled within each cohort; "
        "this is not an average of the bank-level Ginis.",
    )

    setup_style()
    fig, ax = plt.subplots()
    axins = ax.inset_axes([0.08, 0.55, 0.42, 0.38])
    tail_lowers = []
    for index, ((cohort, bank), group) in enumerate(
        table.groupby(["cohort", "bank"], sort=False)
    ):
        amounts = positive_finite(group["amount_in"])
        if amounts.size:
            x, y = lorenz(amounts)
            color = plt.get_cmap("tab10")(index)
            ax.plot(x, y, label=f"{cohort} — {bank}", color=color)
            axins.plot(x, y, color=color, linewidth=1)
            tail_lowers.append(float(y[x >= 0.9].min()))
    ax.plot([0, 1], [0, 1], linestyle="--", color="black", linewidth=1, label="Equality")
    ax.set_xlabel("Cumulative share of transactions")
    ax.set_ylabel("Cumulative share of incoming amount")
    ax.set_title("Lorenz curves by cohort and bank")
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.2),
        ncol=3,
        fontsize=8,
    )
    tail_lower = max(0.0, min(tail_lowers) - 0.03)
    axins.set_xlim(0.9, 1.0)
    axins.set_ylim(tail_lower, 1.005)
    axins.set_xticks([0.9, 0.95, 1.0])
    axins.xaxis.set_major_formatter(PercentFormatter(1))
    axins.yaxis.set_major_formatter(PercentFormatter(1))
    axins.set_title("90–100% of transactions", fontsize=8)
    save_figure(fig, "f3_4", "lorenz_concentration")
    print(
        f"Concentration summaries: {len(summary)} units, "
        f"{len(cohort_summary)} pooled cohorts"
    )


if __name__ == "__main__":
    main()
