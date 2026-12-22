from importlib import import_module
import unittest

import numpy as np
import pandas as pd

concentration = import_module("ch3_eda.34_concentration")


class ConcentrationTests(unittest.TestCase):
    def test_top_amount_share_uses_ceiling_transaction_count(self):
        amounts = np.arange(1, 1001, dtype=float)
        total = amounts.sum()

        self.assertAlmostEqual(
            concentration.top_amount_share(amounts, 0.001), amounts[-1] / total
        )
        self.assertAlmostEqual(
            concentration.top_amount_share(amounts, 0.20),
            amounts[-200:].sum() / total,
        )

    def test_cohort_gini_pools_transactions_and_excludes_nonpositive_amounts(self):
        table = pd.DataFrame(
            {
                "cohort": ["A", "A", "A", "B1", "B1"],
                "bank": ["X", "X", "Y", "X", "Y"],
                "amount_in": [1, 3, 0, 5, -1],
            }
        )

        result = concentration.cohort_gini_summary(table).set_index("cohort")

        self.assertEqual(result.loc["A", "positive_incoming_n"], 2)
        self.assertEqual(result.loc["A", "gini"], 0.25)
        self.assertEqual(result.loc["B1", "positive_incoming_n"], 1)
        self.assertEqual(result.loc["B1", "gini"], 0.0)


if __name__ == "__main__":
    unittest.main()
