import unittest

import pandas as pd

from ch3_eda.utils.io import check_row_count, parse_vnd, standardize_raw_frame
from ch3_eda.utils.stats import bootstrap_ci


class AnalysisTableTests(unittest.TestCase):
    def test_parse_vnd_handles_grouped_values_and_missing_values(self):
        self.assertEqual(parse_vnd("1,250,000"), 1_250_000)
        self.assertEqual(parse_vnd("(2,500)"), -2_500)
        self.assertIs(parse_vnd(""), pd.NA)

    def test_standardize_raw_frame_preserves_separate_amounts_and_net(self):
        raw = pd.DataFrame(
            [
                {
                    "PageId": "3",
                    "STT": "12",
                    "Date": "13/09/2024",
                    "Time": "12:30:00",
                    "DebitAmount": "1,000",
                    "CreditAmount": "5,000",
                },
                {
                    "PageId": "3",
                    "STT": "13",
                    "Date": "13/09/2024",
                    "Time": "",
                    "DebitAmount": "",
                    "CreditAmount": "0",
                },
            ]
        )
        result = standardize_raw_frame(
            raw,
            cohort="B1",
            bank="BIDV",
            source_file="data/interim/extracted_b1/sample.csv",
        )
        self.assertEqual(result.loc[0, "amount_in"], 5_000)
        self.assertEqual(result.loc[0, "amount_out"], 1_000)
        self.assertEqual(result.loc[0, "amount_net"], 4_000)
        self.assertTrue(result.loc[0, "amount_in_multiple_1000"])
        self.assertEqual(result.loc[0, "time_source"], "observed")
        self.assertEqual(result.loc[1, "time_source"], "missing")

    def test_row_count_check_rejects_mismatch(self):
        frame = pd.DataFrame({"value": [1, 2]})
        self.assertEqual(check_row_count(frame, 2), 2)
        with self.assertRaisesRegex(ValueError, "expected 3"):
            check_row_count(frame, 3, "synthetic table")

    def test_bootstrap_point_estimate_uses_full_input(self):
        values = list(range(1, 101))
        point, lower, upper = bootstrap_ci(
            values,
            lambda sample: sample.mean(),
            n_resamples=20,
            seed=42,
            max_sample=10,
        )
        self.assertEqual(point, 50.5)
        self.assertLessEqual(lower, upper)


if __name__ == "__main__":
    unittest.main()
