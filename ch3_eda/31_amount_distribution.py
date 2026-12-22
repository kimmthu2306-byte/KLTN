import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from ch3_eda import config
from ch3_eda.utils.io import load_analysis_table, save_table
from ch3_eda.utils.plotting import save_figure, setup_style
from ch3_eda.utils.stats import fit_distributions, positive_finite


def main():
    table = load_analysis_table()
    rows = []
    fit_rows = []
    for cohort, group in table.groupby("cohort", sort=False):
        amounts = positive_finite(group["amount_in"])
        if amounts.size == 0:
            continue
        rows.append(
            {
                "cohort": cohort,
                "rows": len(group),
                "positive_incoming_n": int(amounts.size),
                "zero_incoming_n": int(group["amount_in"].eq(0).sum()),
                "incoming_total_vnd": float(amounts.sum()),
                "incoming_mean_vnd": float(np.mean(amounts)),
                "incoming_median_vnd": float(np.median(amounts)),
                "incoming_p90_vnd": float(np.percentile(amounts, 90)),
                "incoming_p95_vnd": float(np.percentile(amounts, 95)),
                "incoming_p99_vnd": float(np.percentile(amounts, 99)),
                "round_1000_share": float(
                    group.loc[group["amount_in"].gt(0), "amount_in_multiple_1000"].mean()
                ),
            }
        )
        for fit in fit_distributions(amounts):
            fit_rows.append({"cohort": cohort, **fit})

    summary = pd.DataFrame(rows)
    fit_table = pd.DataFrame(fit_rows)
    save_table(
        summary,
        "t3_1_amount_summary",
        "Positive incoming amounts by cohort; values are VND.",
    )
    save_table(
        fit_table,
        "t3_1_distribution_fits",
        "Continuous distribution fits are exploratory diagnostics; VND values are discrete and often rounded.",
    )

    setup_style()
    fig, ax = plt.subplots()
    all_amounts = positive_finite(table["amount_in"])
    min_amount = float(all_amounts.min())
    max_amount = float(all_amounts.max())
    lower = min_amount if min_amount < max_amount else min_amount / 10
    bins = np.geomspace(lower, max_amount, 45)
    for cohort, group in table.groupby("cohort", sort=False):
        amounts = positive_finite(group["amount_in"])
        if amounts.size:
            ax.hist(amounts, bins=bins, density=True, histtype="step", linewidth=1.8, label=cohort)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Incoming amount (VND, log scale)")
    ax.set_ylabel("Density (log scale)")
    ax.set_title("Incoming amount distributions by cohort")
    ax.legend(title="Cohort")
    save_figure(fig, "f3_1", "amount_distribution")
    print(f"Wrote {len(summary)} cohort summaries and {len(fit_table)} fit rows")


if __name__ == "__main__":
    main()
