import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ch4_common.time import seconds_between


class SecondsBetweenTests(unittest.TestCase):
    def test_is_independent_of_datetime_resolution(self):
        origin = pd.Timestamp("2024-09-13 12:00:00")
        for resolution in ("ns", "us", "ms", "s"):
            with self.subTest(resolution=resolution):
                values = pd.Series(
                    [origin, origin + pd.Timedelta(seconds=90)],
                    dtype=f"datetime64[{resolution}]",
                )
                result = seconds_between(values, values.iloc[0])
                self.assertEqual(result.tolist(), [0.0, 90.0])


if __name__ == "__main__":
    unittest.main()
