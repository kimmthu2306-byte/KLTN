import numpy as np
from scipy import stats


def positive_finite(values):
    values = np.asarray(values, dtype=float)
    return values[np.isfinite(values) & (values > 0)]


def gini(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if np.any(values < 0):
        raise ValueError("Gini requires non-negative values")
    if values.size == 0:
        return np.nan
    total = values.sum()
    if total == 0:
        return 0.0
    ordered = np.sort(values)
    n = ordered.size
    ranks = np.arange(1, n + 1, dtype=float)
    return float((2 * np.dot(ranks, ordered) / (n * total)) - (n + 1) / n)


def lorenz(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if np.any(values < 0):
        raise ValueError("Lorenz curve requires non-negative values")
    if values.size == 0:
        return np.array([0.0]), np.array([0.0])
    ordered = np.sort(values)
    total = ordered.sum()
    population_share = np.linspace(0.0, 1.0, ordered.size + 1)
    if total == 0:
        return population_share, np.zeros(ordered.size + 1)
    value_share = np.concatenate(([0.0], np.cumsum(ordered) / total))
    return population_share, value_share


def benford_counts(values):
    values = positive_finite(values)
    first_digits = np.floor(values / (10 ** np.floor(np.log10(values)))).astype(int)
    first_digits = first_digits[(first_digits >= 1) & (first_digits <= 9)]
    counts = np.bincount(first_digits, minlength=10)[1:10]
    expected_share = np.log10(1 + 1 / np.arange(1, 10))
    expected_counts = expected_share * first_digits.size
    statistic = (
        float(np.sum((counts - expected_counts) ** 2 / expected_counts))
        if first_digits.size
        else np.nan
    )
    p_value = (
        float(stats.chi2.sf(statistic, df=8))
        if first_digits.size and np.all(expected_counts > 0)
        else np.nan
    )
    return {
        "digits": np.arange(1, 10),
        "counts": counts,
        "expected_share": expected_share,
        "expected_counts": expected_counts,
        "chi_square": statistic,
        "p_value": p_value,
        "n": int(first_digits.size),
    }


def bootstrap_ci(values, statistic, n_resamples=300, confidence=0.95, seed=42, max_sample=None):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return np.nan, np.nan, np.nan
    rng = np.random.default_rng(seed)
    point = float(statistic(values))
    if max_sample is not None and values.size > max_sample:
        values = rng.choice(values, size=max_sample, replace=False)
    estimates = np.empty(n_resamples, dtype=float)
    for index in range(n_resamples):
        sample = rng.choice(values, size=values.size, replace=True)
        estimates[index] = statistic(sample)
    alpha = (1 - confidence) / 2
    lower, upper = np.quantile(estimates, [alpha, 1 - alpha])
    return point, float(lower), float(upper)


def fit_distributions(values):
    """Fit common continuous families; diagnostic only for discrete VND amounts."""
    values = positive_finite(values)
    if values.size < 3:
        return []

    candidates = (
        ("lognormal", stats.lognorm, {"floc": 0}),
        ("gamma", stats.gamma, {"floc": 0}),
        ("exponential", stats.expon, {"floc": 0}),
        ("pareto", stats.pareto, {"floc": 0}),
    )
    rows = []
    for name, distribution, fit_kwargs in candidates:
        try:
            parameters = distribution.fit(values, **fit_kwargs)
            log_likelihood = float(np.sum(distribution.logpdf(values, *parameters)))
            if not np.isfinite(log_likelihood):
                continue
            parameter_count = len(parameters)
            ks_statistic = float(stats.kstest(values, distribution.cdf, args=parameters).statistic)
            rows.append(
                {
                    "distribution": name,
                    "n": int(values.size),
                    "parameters": ",".join(f"{value:.8g}" for value in parameters),
                    "log_likelihood": log_likelihood,
                    "aic": float(2 * parameter_count - 2 * log_likelihood),
                    "ks_statistic": ks_statistic,
                }
            )
        except (ValueError, FloatingPointError, RuntimeError):
            continue
    return sorted(rows, key=lambda row: row["aic"])
