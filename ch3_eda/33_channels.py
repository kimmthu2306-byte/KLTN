import matplotlib.pyplot as plt

from ch3_eda.utils.io import load_analysis_table, save_table
from ch3_eda.utils.plotting import save_figure, setup_style


def main():
    table = load_analysis_table()
    valid = table[table["channel"].notna() & table["channel"].astype(str).ne("")].copy()
    summary = (
        valid.groupby(["cohort", "channel"], dropna=False)
        .agg(rows=("row_id", "size"), incoming_vnd=("amount_in", "sum"))
        .reset_index()
    )
    summary["share_within_cohort"] = summary["rows"] / summary.groupby("cohort")["rows"].transform("sum")
    save_table(summary, "t3_3_channels", "Channel counts and incoming totals; only sources with a channel field are included.")

    setup_style()
    fig, ax = plt.subplots()
    pivot = summary.pivot(index="channel", columns="cohort", values="rows").fillna(0)
    pivot.plot(kind="bar", ax=ax)
    ax.set_xlabel("Channel")
    ax.set_ylabel("Rows")
    ax.set_title("Transaction rows by channel")
    ax.tick_params(axis="x", rotation=25)
    ax.legend(title="Cohort")
    save_figure(fig, "f3_3", "channels")
    print(f"Rows with channel value: {len(valid):,} / {len(table):,}")


if __name__ == "__main__":
    main()
