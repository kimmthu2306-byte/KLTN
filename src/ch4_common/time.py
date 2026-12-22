"""Time-difference helpers for resolution-independent seconds."""

from __future__ import annotations

import pandas as pd


def seconds_between(
    later: pd.Series,
    earlier: pd.Series | pd.Timestamp | str,
) -> pd.Series:
    """Return ``later - earlier`` in seconds without assuming datetime resolution."""
    later_values = pd.to_datetime(later)
    earlier_values = pd.to_datetime(earlier)
    difference = later_values - earlier_values
    if not isinstance(difference, pd.Series):
        raise TypeError("seconds_between expects a pandas Series as its first argument.")
    return difference.dt.total_seconds()
