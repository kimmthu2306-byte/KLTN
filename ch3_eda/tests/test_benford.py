import unittest
from importlib import import_module

import pandas as pd

benford = import_module("ch3_eda.35_benford")


class BenfordAnalysisTests(unittest.TestCase):
    def test_common_amount_table_reports_shares_and_cumulative_shares(self):
        table = pd.DataFrame(
            {
                "cohort": ["A"] * 6,
                "amount_in": [1_000, 1_000, 2_000, 3_000, 3_000, 3_000],
            }
        )

        result = benford.most_common_amounts(table)

        self.assertEqual(result["amount_vnd"].tolist(), [3_000, 1_000, 2_000])
        self.assertEqual(result["transaction_n"].tolist(), [3, 2, 1])
        self.assertAlmostEqual(result.loc[0, "cumulative_share_pct"], 50.0)
        self.assertAlmostEqual(result.loc[1, "cumulative_share_pct"], 100 * 5 / 6)
        self.assertAlmostEqual(result.loc[2, "cumulative_share_pct"], 100.0)

    def test_nonround_benford_uses_only_amounts_not_divisible_by_1000(self):
        table = pd.DataFrame(
            {
                "cohort": ["A"] * 6,
                "amount_in": [1_000, 1_001, 2_000, 2_002, 5_003, 5_000],
            }
        )

        summary, digits = benford.nonround_benford_tables(table)

        self.assertEqual(summary.loc[0, "n_nonround_vnd"], 3)
        self.assertAlmostEqual(summary.loc[0, "nonround_share_pct"], 50.0)
        self.assertEqual(digits["observed_n"].sum(), 3)

    def test_magnitude_table_includes_small_amounts_and_requested_bands(self):
        table = pd.DataFrame(
            {
                "cohort": ["A"] * 5,
                "amount_in": [5_000, 12_345, 234_567, 5_123_456, 15_000_000],
            }
        )

        result = benford.benford_by_magnitude(table)

        self.assertEqual(result.groupby("magnitude_range")["n_transactions"].first().sum(), 5)
        self.assertEqual(result["first_digit"].nunique(), 9)

    def test_percent_tick_uses_comma_decimal_separator(self):
        self.assertEqual(benford.percent_tick(12.5, None), "12,5%")


if __name__ == "__main__":
    unittest.main()
