import unittest
from importlib import import_module

import pandas as pd

bank_detail = import_module("ch3_eda.40_bank_detail")


class BankDetailTests(unittest.TestCase):
    def test_ecdf_percent_formatter_converts_fraction_to_percent(self):
        self.assertEqual(bank_detail._fraction_percent_tick(0.25, None), "25,0%")

    def test_bank_amount_tables_include_tail_thresholds_and_key_denominations(self):
        table = pd.DataFrame(
            {
                "cohort": ["B1"] * 5,
                "bank": ["BIDV"] * 5,
                "amount_in": [100_000, 100_000, 200_000, 10_000_000, 100_000_000],
            }
        )

        summary, thresholds, denominations, common = bank_detail.bank_amount_summaries(
            table
        )

        self.assertEqual(summary.loc[0, "positive_incoming_n"], 5)
        self.assertAlmostEqual(summary.loc[0, "incoming_p90_vnd"], 64_000_000)
        self.assertEqual(
            thresholds.loc[thresholds["threshold_vnd"].eq(100_000_000), "transaction_n"].iloc[0],
            1,
        )
        self.assertEqual(
            denominations.loc[denominations["amount_vnd"].eq(100_000), "transaction_n"].iloc[0],
            2,
        )
        self.assertEqual(len(common), 4)

    def test_nonround_benford_is_reported_per_bank(self):
        table = pd.DataFrame(
            {
                "cohort": ["B1"] * 7,
                "bank": ["BIDV"] * 4 + ["Vietinbank"] * 3,
                "amount_in": [1_000, 1_001, 2_002, 3_000, 2_000, 2_001, 5_005],
            }
        )

        summary, digits = bank_detail.bank_nonround_benford(table)

        counts = summary.set_index("bank")["nonround_incoming_n"].to_dict()
        self.assertEqual(counts, {"BIDV": 2, "Vietinbank": 2})
        self.assertEqual(digits.groupby("bank")["observed_n"].sum().to_dict(), counts)

    def test_temporal_tables_use_only_shared_dates_for_each_pair(self):
        table = pd.DataFrame(
            [
                ("B1", "BIDV", "2024-09-15", "2024-09-15 10:00", "10:00"),
                ("B1", "BIDV", "2024-09-16", "2024-09-16 08:00", "08:00"),
                ("B1", "BIDV", "2024-09-16", "2024-09-16 08:30", "08:30"),
                ("B1", "Vietinbank", "2024-09-16", "2024-09-16 09:00", "09:00"),
                ("C", "Agribank", "2024-09-10", None, None),
                ("C", "Agribank", "2024-09-11", None, None),
                ("C", "Vietinbank", "2024-09-10", "2024-09-10 10:00", "10:00"),
                ("C", "Vietinbank", "2024-09-11", "2024-09-11 11:00", "11:00"),
                ("C", "Vietinbank", "2024-09-12", "2024-09-12 12:00", "12:00"),
            ],
            columns=["cohort", "bank", "transaction_date", "event_time", "raw_time"],
        )
        table["transaction_date"] = pd.to_datetime(table["transaction_date"])
        table["event_time"] = pd.to_datetime(table["event_time"])

        result = bank_detail.bank_temporal_patterns(table)

        b1 = result.loc[result["cohort"].eq("B1")]
        self.assertEqual(set(b1["window_start"]), {"2024-09-16"})
        self.assertEqual(set(b1["time_basis"]), {"hour"})
        self.assertEqual(b1.groupby("bank")["transaction_n"].sum().to_dict(), {
            "BIDV": 2,
            "Vietinbank": 1,
        })
        cohort_c = result.loc[result["cohort"].eq("C")]
        self.assertEqual(set(cohort_c["time_basis"]), {"day"})
        self.assertEqual(set(cohort_c["period"]), {"2024-09-10", "2024-09-11"})
        self.assertEqual(
            cohort_c.groupby("bank")["share_pct"].sum().round(8).to_dict(),
            {"Agribank": 100.0, "Vietinbank": 100.0},
        )
        self.assertEqual(
            cohort_c.groupby("bank")["window_time_of_day_n"].first().to_dict(),
            {"Agribank": 0, "Vietinbank": 2},
        )


if __name__ == "__main__":
    unittest.main()
