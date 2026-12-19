"""Historical US asset-class returns and risk statistics (standard library only).

The data is a committed snapshot of Damodaran's 1928-2025 annual series. Every
number the advisor shows about markets comes from this module; the LLM only
reads the results.

Design choices that matter:

* Returns are annual and nominal in the file; ``real`` series are derived by
  deflating with CPI-U. The optimizer and projections work in **real** terms so
  a 30-year projection is expressed in today's dollars.
* Only assets with a total-return series are eligible for the optimizer. The
  workbook's "real estate" column is home-price appreciation only (no rent) and
  "gold" is a price with no cash flow, so including them would manufacture a
  low-volatility, low-correlation "free lunch". They are reported as reference
  data and explicitly excluded.
* The efficient frontier is enumerated on a 2% grid over four long-only assets
  with caps. That is deliberately boring: no solver, no convergence risk, and
  every point is reproducible.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "market_history.json"

ASSET_LABELS: dict[str, str] = {
    "us_large_cap": "US large-cap equity (S&P 500)",
    "us_small_cap": "US small-cap equity",
    "t_bill_3m": "Cash (3-month T-bills)",
    "t_bond_10y": "US Treasury bonds (10-year)",
    "baa_corporate": "US corporate bonds (Baa)",
    "real_estate_price": "US home prices (price only)",
    "gold_price": "Gold (spot price)",
}

# Eligible for long-term portfolio construction. Cash is handled by the cash
# policy, not by the risk portfolio.
PORTFOLIO_ASSETS: tuple[str, ...] = (
    "us_large_cap",
    "us_small_cap",
    "t_bond_10y",
    "baa_corporate",
)

# Long-only position caps for the optimizer. Small caps and credit are capped
# because their historical premiums are the least stable inputs in the dataset.
DEFAULT_CAPS: dict[str, float] = {
    "us_large_cap": 0.90,
    "us_small_cap": 0.20,
    "t_bond_10y": 0.80,
    "baa_corporate": 0.40,
}

CASH_ASSET = "t_bill_3m"
INFLATION_KEY = "inflation"


@dataclass(frozen=True)
class History:
    years: tuple[int, ...]
    nominal: dict[str, tuple[float, ...]]
    inflation: tuple[float, ...]
    real: dict[str, tuple[float, ...]]

    @property
    def start_year(self) -> int:
        return self.years[0]

    @property
    def end_year(self) -> int:
        return self.years[-1]

    def series(self, key: str, *, real: bool = True) -> tuple[float, ...]:
        if key == INFLATION_KEY:
            return self.inflation
        return (self.real if real else self.nominal)[key]


def _cagr(values: Iterable[float]) -> float:
    values = list(values)
    growth = 1.0
    for value in values:
        growth *= 1.0 + value
    return growth ** (1.0 / len(values)) - 1.0


def _stdev(values: Iterable[float]) -> float:
    values = list(values)
    return statistics.stdev(values) if len(values) > 1 else 0.0


def _max_drawdown(values: Iterable[float]) -> float:
    """Largest peak-to-trough decline of a annually-rebalanced index."""
    index = 1.0
    peak = 1.0
    worst = 0.0
    for value in values:
        index *= 1.0 + value
        peak = max(peak, index)
        worst = min(worst, index / peak - 1.0)
    return worst


@lru_cache(maxsize=1)
def get_history() -> History:
    payload = json.loads(DATA_PATH.read_text())
    years = tuple(int(y) for y in payload["years"])
    nominal = {key: tuple(float(v) for v in values) for key, values in payload["series"].items()}
    inflation = tuple(float(v) for v in payload["inflation"])
    if len(inflation) != len(years):
        raise ValueError("market_history.json: inflation length does not match years")
    for key, values in nominal.items():
        if len(values) != len(years):
            raise ValueError(f"market_history.json: series {key} length does not match years")
    if list(years) != sorted(years):
        raise ValueError("market_history.json: years must be sorted")
    real = {
        key: tuple((1.0 + value) / (1.0 + cpi) - 1.0 for value, cpi in zip(values, inflation))
        for key, values in nominal.items()
    }
    return History(years=years, nominal=nominal, inflation=inflation, real=real)


@lru_cache(maxsize=1)
def asset_stats() -> dict[str, dict]:
    """Per-asset summary statistics, nominal and real."""
    history = get_history()
    out: dict[str, dict] = {}
    for key in (*PORTFOLIO_ASSETS, CASH_ASSET, "real_estate_price", "gold_price"):
        nominal = history.nominal[key]
        real = history.real[key]
        out[key] = {
            "key": key,
            "label": ASSET_LABELS[key],
            "eligible_for_portfolio": key in PORTFOLIO_ASSETS,
            "years": len(nominal),
            "cagr_nominal": _cagr(nominal),
            "cagr_real": _cagr(real),
            "mean_nominal": statistics.fmean(nominal),
            "mean_real": statistics.fmean(real),
            "stdev_nominal": _stdev(nominal),
            "stdev_real": _stdev(real),
            "worst_year_nominal": min(nominal),
            "worst_year_real": min(real),
            "best_year_nominal": max(nominal),
            "best_year_real": max(real),
            "max_drawdown_nominal": _max_drawdown(nominal),
            "max_drawdown_real": _max_drawdown(real),
        }
    return out


def _series(keys: tuple[str, ...], *, real: bool) -> dict[str, tuple[float, ...]]:
    history = get_history()
    return {key: history.series(key, real=real) for key in keys}


@lru_cache(maxsize=8)
def covariance_matrix(keys: tuple[str, ...] = PORTFOLIO_ASSETS, *, real: bool = True) -> tuple[tuple[float, ...], ...]:
    """Sample covariance of annual returns (n-1 denominator)."""
    series = _series(keys, real=real)
    rows = []
    for a in keys:
        row = []
        mean_a = statistics.fmean(series[a])
        for b in keys:
            mean_b = statistics.fmean(series[b])
            cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(series[a], series[b]))
            row.append(cov / (len(series[a]) - 1))
        rows.append(tuple(row))
    return tuple(rows)


@lru_cache(maxsize=8)
def correlation_matrix(keys: tuple[str, ...] = PORTFOLIO_ASSETS, *, real: bool = True) -> dict[str, dict[str, float]]:
    cov = covariance_matrix(keys, real=real)
    vol = [math.sqrt(cov[i][i]) for i in range(len(keys))]
    return {
        a: {
            b: (cov[i][j] / (vol[i] * vol[j]) if vol[i] and vol[j] else 0.0)
            for j, b in enumerate(keys)
        }
        for i, a in enumerate(keys)
    }


def _portfolio_moments(weights: tuple[float, ...], keys: tuple[str, ...], *, real: bool) -> tuple[float, float]:
    series = _series(keys, real=real)
    means = [statistics.fmean(series[key]) for key in keys]
    expected = sum(w * m for w, m in zip(weights, means))
    cov = covariance_matrix(keys, real=real)
    variance = sum(
        weights[i] * weights[j] * cov[i][j]
        for i in range(len(keys))
        for j in range(len(keys))
    )
    return expected, math.sqrt(max(variance, 0.0))


def portfolio_stats(weights: dict[str, float] | tuple[float, ...], *, real: bool = True) -> dict:
    """Statistics for a fixed-weight, annually rebalanced portfolio."""
    if isinstance(weights, dict):
        keys = tuple(weights)
        vector = tuple(weights[k] for k in keys)
    else:
        keys = PORTFOLIO_ASSETS
        vector = tuple(weights)
    total = sum(vector)
    if total <= 0:
        raise ValueError("portfolio weights must sum to a positive number")
    vector = tuple(w / total for w in vector)

    series = _series(keys, real=real)
    portfolio_series = tuple(
        sum(w * series[key][i] for w, key in zip(vector, keys))
        for i in range(len(series[keys[0]]))
    )
    expected, vol = _portfolio_moments(vector, keys, real=real)
    cash_mean = statistics.fmean(_series((CASH_ASSET,), real=real)[CASH_ASSET])
    return {
        "assets": list(keys),
        "weights": {key: round(w, 6) for key, w in zip(keys, vector)},
        "expected_return": expected,
        "volatility": vol,
        "cagr": _cagr(portfolio_series),
        "mean_return": statistics.fmean(portfolio_series),
        "worst_year": min(portfolio_series),
        "best_year": max(portfolio_series),
        "max_drawdown": _max_drawdown(portfolio_series),
        "sharpe": ((expected - cash_mean) / vol) if vol else None,
        "risk_free_mean": cash_mean,
    }


@dataclass(frozen=True)
class FrontierPoint:
    weights: tuple[float, ...]
    expected_return: float
    volatility: float

    @property
    def sharpe(self) -> float:
        cash_mean = statistics.fmean(_series((CASH_ASSET,), real=True)[CASH_ASSET])
        return (self.expected_return - cash_mean) / self.volatility if self.volatility else 0.0


def _weight_grid(step: float) -> Iterable[tuple[float, ...]]:
    """All long-only weights on a ``step`` grid across PORTFOLIO_ASSETS."""
    n = len(PORTFOLIO_ASSETS)
    steps = round(1.0 / step)

    def walk(prefix: tuple[int, ...], remaining: int) -> Iterable[tuple[int, ...]]:
        if len(prefix) == n - 1:
            yield (*prefix, remaining)
            return
        for value in range(remaining + 1):
            yield from walk((*prefix, value), remaining - value)

    for counts in walk((), steps):
        yield tuple(count / steps for count in counts)


@lru_cache(maxsize=4)
def _frontier_points(step: float = 0.02, caps_key: tuple[tuple[str, float], ...] = tuple(DEFAULT_CAPS.items())) -> tuple[FrontierPoint, ...]:
    caps = dict(caps_key)
    cov = covariance_matrix()
    means = [statistics.fmean(_series((key,), real=True)[key]) for key in PORTFOLIO_ASSETS]
    # Bucket volatility to 0.25pp and keep the best return per bucket; then a
    # running maximum makes the result monotone (no point is dominated).
    buckets: dict[int, FrontierPoint] = {}
    for weights in _weight_grid(step):
        if any(w > caps[key] + 1e-9 for w, key in zip(weights, PORTFOLIO_ASSETS)):
            continue
        variance = sum(
            weights[i] * weights[j] * cov[i][j]
            for i in range(len(weights))
            for j in range(len(weights))
        )
        vol = math.sqrt(max(variance, 0.0))
        expected = sum(w * m for w, m in zip(weights, means))
        bucket = round(vol / 0.0025)
        current = buckets.get(bucket)
        if current is None or expected > current.expected_return:
            buckets[bucket] = FrontierPoint(weights=weights, expected_return=expected, volatility=vol)

    points: list[FrontierPoint] = []
    best = -math.inf
    for bucket in sorted(buckets):
        point = buckets[bucket]
        if point.expected_return > best + 1e-12:
            points.append(point)
            best = point.expected_return
    return tuple(points)


def efficient_frontier(*, step: float = 0.02) -> list[dict]:
    """Monotone efficient frontier for the eligible assets."""
    out = []
    for point in _frontier_points(step):
        stats = portfolio_stats(dict(zip(PORTFOLIO_ASSETS, point.weights)))
        out.append({
            "weights": stats["weights"],
            "expected_return": stats["expected_return"],
            "volatility": stats["volatility"],
            "cagr": stats["cagr"],
            "worst_year": stats["worst_year"],
            "max_drawdown": stats["max_drawdown"],
            "sharpe": stats["sharpe"],
        })
    return out


def best_portfolio_for_volatility(target_volatility: float) -> dict:
    """Highest expected return on the historical frontier at or below a vol cap.

    If the cap is below the minimum-variance portfolio's volatility, the
    minimum-variance mix is blended with cash until the cap is met. That is the
    only honest way to go below the risk of the bond-heavy minimum-variance
    portfolio; it is reported as ``binding = "cash_blend"``.
    """
    points = _frontier_points()
    if not points:
        raise ValueError("empty frontier")
    eligible = [p for p in points if p.volatility <= target_volatility + 1e-9]
    if eligible:
        point = eligible[-1]
        stats = portfolio_stats(dict(zip(PORTFOLIO_ASSETS, point.weights)))
        stats["binding"] = "volatility_cap"
    else:
        minimum = min(points, key=lambda p: p.volatility)
        risky = dict(zip(PORTFOLIO_ASSETS, minimum.weights))
        share = min(target_volatility / minimum.volatility, 1.0) if minimum.volatility else 1.0
        blended = {key: weight * share for key, weight in risky.items()}
        blended[CASH_ASSET] = 1.0 - share
        stats = portfolio_stats(blended)
        stats["binding"] = "cash_blend"
    stats["target_volatility"] = target_volatility
    stats["grid_step"] = 0.02
    return stats


def max_sharpe_portfolio() -> dict:
    points = _frontier_points()
    point = max(points, key=lambda p: p.sharpe)
    stats = portfolio_stats(dict(zip(PORTFOLIO_ASSETS, point.weights)))
    stats["grid_step"] = 0.02
    return stats


def rolling_return_percentiles(
    weights: dict[str, float], *, window: int = 10, real: bool = True
) -> dict:
    """Distribution of annualized returns over overlapping ``window``-year periods."""
    keys = tuple(weights)
    series = _series(keys, real=real)
    portfolio = [
        sum(weights[key] * series[key][i] for key in keys)
        for i in range(len(series[keys[0]]))
    ]
    if len(portfolio) < window:
        return {"window_years": window, "observations": 0}
    annualized = []
    for start in range(len(portfolio) - window + 1):
        growth = 1.0
        for value in portfolio[start : start + window]:
            growth *= 1.0 + value
        annualized.append(growth ** (1.0 / window) - 1.0)
    annualized.sort()
    return {
        "window_years": window,
        "observations": len(annualized),
        "p10": _percentile(annualized, 0.10),
        "p50": _percentile(annualized, 0.50),
        "p90": _percentile(annualized, 0.90),
        "worst": annualized[0],
        "best": annualized[-1],
    }


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("empty sample")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (position - lower)


def bootstrap_terminal_wealth(
    weights: dict[str, float],
    *,
    initial: float,
    annual_contribution: float,
    years: int,
    paths: int = 2000,
    block_years: int = 5,
    seed: int = 20260101,
) -> dict:
    """Block-bootstrap projection in real (today's) dollars.

    Overlapping 5-year blocks preserve some of the serial correlation that an
    i.i.d. draw would destroy. Contributions are added at the start of each
    year. The result is a range, not a promise.
    """
    if years <= 0:
        raise ValueError("years must be positive")
    keys = tuple(weights)
    series = _series(keys, real=True)
    portfolio = [
        sum(weights[key] * series[key][i] for key in keys)
        for i in range(len(series[keys[0]]))
    ]
    n = len(portfolio)
    rng = random.Random(seed)
    blocks_needed = math.ceil(years / block_years)
    terminals: list[float] = []
    for _ in range(paths):
        returns: list[float] = []
        for _ in range(blocks_needed):
            start = rng.randrange(n)
            for offset in range(block_years):
                returns.append(portfolio[(start + offset) % n])
        balance = initial
        for value in returns[:years]:
            balance = (balance + annual_contribution) * (1.0 + value)
        terminals.append(balance)
    terminals.sort()

    cash_cagr = _cagr(_series((CASH_ASSET,), real=True)[CASH_ASSET])
    cash_balance = initial
    for _ in range(years):
        cash_balance = (cash_balance + annual_contribution) * (1.0 + cash_cagr)

    return {
        "years": years,
        "paths": paths,
        "block_years": block_years,
        "seed": seed,
        "initial": initial,
        "annual_contribution": annual_contribution,
        "p10": _percentile(terminals, 0.10),
        "p25": _percentile(terminals, 0.25),
        "p50": _percentile(terminals, 0.50),
        "p75": _percentile(terminals, 0.75),
        "p90": _percentile(terminals, 0.90),
        "mean": statistics.fmean(terminals),
        "all_cash_p50": cash_balance,
        "cash_cagr_real": cash_cagr,
        "note": (
            "Real (today's) dollars. Annual contributions are added at the start of each "
            "year. Returns are bootstrapped in 5-year blocks from the historical series; "
            "this is a scenario range, not a forecast."
        ),
    }


def reference_payload() -> dict:
    """Compact, JSON-safe market reference for the API and the LLM tool."""
    stats = asset_stats()
    return {
        "source": "Damodaran/NYU Stern, annual US returns 1928-2025",
        "window": {"start": get_history().start_year, "end": get_history().end_year},
        "assets": {
            key: {
                "label": value["label"],
                "eligible_for_portfolio": value["eligible_for_portfolio"],
                "cagr_real": value["cagr_real"],
                "mean_real": value["mean_real"],
                "stdev_real": value["stdev_real"],
                "worst_year_real": value["worst_year_real"],
                "max_drawdown_real": value["max_drawdown_real"],
            }
            for key, value in stats.items()
        },
        "correlations_real": {
            a: {b: round(r, 4) for b, r in row.items()}
            for a, row in correlation_matrix().items()
        },
        "portfolio_assets": list(PORTFOLIO_ASSETS),
        "excluded_reason": {
            "real_estate_price": "Price appreciation only; no rental income, not a REIT total return.",
            "gold_price": "Spot price only; no cash flow.",
        },
        "caveats": [
            "US-only, backward-looking, and survivorship-prone; not a forecast.",
            "Nominal series deflated by CPI-U to express results in today's dollars.",
            "The optimizer uses a 2% weight grid and long-only caps; it is a transparent approximation, not a unique optimum.",
        ],
    }
