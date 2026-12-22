import pandas as pd
import matplotlib.pyplot as plt

from ch3_eda.utils.io import load_analysis_table, save_table
from ch3_eda.utils.plotting import save_figure, setup_style


def main():
    table = load_analysis_table()
    valid = table.dropna(subset=["event_time"]).copy()
    valid["hour"] = valid["event_time"].dt.hour
    hourly = (
        valid.groupby(["cohort", "hour", "time_source"], dropna=False)
        .agg(rows=("row_id", "size"), incoming_vnd=("amount_in", "sum"))
        .reset_index()
    )
    daily = (
        valid.groupby(["cohort", "transaction_date", "time_source"], dropna=False)
        .agg(rows=("row_id", "size"), incoming_vnd=("amount_in", "sum"))
        .reset_index()
    )
    coverage = (
        table.assign(has_time=table["event_time"].notna())
        .groupby(["cohort", "time_source"], dropna=False)
        .agg(rows=("row_id", "size"), with_time=("has_time", "sum"))
        .reset_index()
    )
    coverage["time_share"] = coverage["with_time"] / coverage["rows"]
    save_table(hourly, "t3_2_hourly_patterns", "Rows and incoming amount by event hour and time source.")
    save_table(
        daily,
        "t3_2_daily_patterns",
        "Rows grouped by statement transaction date and time source; hour patterns use event_time.",
    )
    save_table(coverage, "t3_2_time_coverage", "Availability of event timestamps by cohort and time source.")

    positive = valid.loc[valid["amount_in"].gt(0)].copy()
    positive["event_date"] = positive["event_time"].dt.normalize()
    positive["hour"] = positive["event_time"].dt.hour
    event_daily = (
        positive.groupby(["cohort", "event_date", "time_source"], dropna=False)
        .agg(rows=("amount_in", "size"), incoming_vnd=("amount_in", "sum"))
        .reset_index()
    )
    event_hourly = (
        positive.groupby(["cohort", "hour", "time_source"], dropna=False)
        .agg(rows=("amount_in", "size"), incoming_vnd=("amount_in", "sum"))
        .reset_index()
    )
    event_hour_by_date = (
        positive.groupby(["cohort", pd.Grouper(key="event_time", freq="h")], dropna=False)
        .agg(rows=("amount_in", "size"), incoming_vnd=("amount_in", "sum"))
        .reset_index()
    )
    save_table(
        event_daily,
        "t3_2_daily_by_event_time",
        "Positive incoming transactions grouped by event-time date and time source.",
    )
    save_table(
        event_hourly,
        "t3_2_hourly_all",
        "Positive incoming transactions grouped by event hour and time source.",
    )
    save_table(
        event_hour_by_date,
        "t3_2_hour_by_date",
        "Positive incoming transactions grouped by cohort and event-time hour.",
    )

    setup_style()
    fig, ax = plt.subplots()
    for cohort, group in valid.groupby("cohort", sort=False):
        counts = group.groupby("hour").size().reindex(range(24), fill_value=0)
        if counts.sum():
            ax.plot(counts.index, counts / counts.sum(), marker="o", markersize=3, label=cohort)
    ax.set_xticks(range(0, 24, 2))
    ax.set_xlabel("Hour of day")
    ax.set_ylabel("Share of timestamped rows")
    ax.set_title("Transaction-time distribution by cohort")
    ax.legend(title="Cohort")
    save_figure(fig, "f3_2", "hourly_patterns")
    print(f"Timestamped rows: {len(valid):,} / {len(table):,}")


if __name__ == "__main__":
    main()
