import importlib.util
import sys
import unittest
from pathlib import Path

import numpy as np


SCRIPT = Path(__file__).resolve().parents[1] / "src" / "18_b1_mask_interp.py"
SPEC = importlib.util.spec_from_file_location("b1_mask_interp", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class InterpolationBoundaryTests(unittest.TestCase):
    def test_all_filtered_anchors_remain_unassigned(self):
        result = MODULE.interpolate_like_assign_time(
            np.asarray([1, 2, 3]),
            np.asarray([0.0, 60.0, 120.0]),
            np.asarray([False, False, False]),
            lambda values: values + 1000.0,
            300,
            True,
        )

        self.assertTrue(np.isnan(result.estimate_seconds).all())
        self.assertTrue(result.uninterpolatable_mask.all())
        self.assertFalse(result.edge_clamped_mask.any())
        self.assertEqual(len(result.trusted_anchor_indices), 0)
        self.assertEqual(result.prior_fallback_candidate_count, 1)

    def test_one_anchor_clamps_only_rows_outside_anchor(self):
        result = MODULE.interpolate_like_assign_time(
            np.asarray([1, 2, 3]),
            np.asarray([0.0, 60.0, 120.0]),
            np.asarray([True, False, True]),
            lambda values: values,
            300,
            False,
        )

        np.testing.assert_array_equal(result.estimate_seconds, [60.0, 60.0, 60.0])
        np.testing.assert_array_equal(
            result.edge_clamped_mask, [True, False, True]
        )
        self.assertFalse(result.uninterpolatable_mask.any())


if __name__ == "__main__":
    unittest.main()
