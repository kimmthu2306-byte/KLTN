import numpy as np
import pandas as pd

from ch3_eda.utils.io import load_analysis_table, save_table


def main():
    table = load_analysis_table()
    rows = []
    for (cohort, bank), group in table.groupby(["cohort", "bank"], sort=False):
        incoming = pd.to_numeric(group["amount_in"], errors="coerce").dropna()
        outgoing = pd.to_numeric(group["amount_out"], errors="coerce").dropna()
        net = pd.to_numeric(group["amount_net"], errors="coerce").dropna()
        rows.append(
            {
                "cohort": cohort,
                "bank": bank,
                "rows": len(group),
                "rows_with_incoming": int(incoming.size),
                "rows_with_outgoing": int(outgoing.size),
                "rows_with_timestamp": int(group["event_time"].notna().sum()),
                "incoming_total_vnd": float(incoming.sum()),
                "outgoing_total_vnd": float(outgoing.sum()),
                "net_total_vnd": float(net.sum()),
                "incoming_median_vnd": float(incoming[incoming.gt(0)].median())
                if incoming.gt(0).any()
                else np.nan,
                "incoming_p95_vnd": float(incoming[incoming.gt(0)].quantile(0.95))
                if incoming.gt(0).any()
                else np.nan,
                "zero_incoming_rows": int(incoming.eq(0).sum()),
                "incoming_multiple_1000_share": float(
                    group.loc[group["amount_in"].gt(0), "amount_in_multiple_1000"].mean()
                ),
            }
        )
    summary = pd.DataFrame(rows)
    save_table(
        summary,
        "t3_6_bank_comparison",
        "Descriptive comparison by cohort and bank. No significance tests are applied.",
    )
    print(f"Bank/cohort groups: {len(summary)}")


if __name__ == "__main__":
    main()
