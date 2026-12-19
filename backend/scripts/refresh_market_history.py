"""Regenerate app/data/market_history.json from Damodaran's workbook.

This is a *development* script. The runtime never downloads anything; it reads
the committed JSON with the standard library only. To refresh the data:

    python -m venv /tmp/dsparse
    /tmp/dsparse/bin/pip install pandas xlrd openpyxl
    /tmp/dsparse/bin/python scripts/refresh_market_history.py /path/to/histretSP.xls

Source: https://pages.stern.nyu.edu/~adamodar/pc/datasets/histretSP.xls

The parsing is deliberately explicit: the workbook's summary rows are not used,
because some of them are misaligned (e.g. the 1928-2025 small-cap summary cell).
Every annual value is read from the year rows and re-checked for completeness.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import sys

import pandas as pd

SERIES = {
    "us_large_cap": 1,
    "us_small_cap": 2,
    "t_bill_3m": 3,
    "t_bond_10y": 4,
    "baa_corporate": 5,
    "real_estate_price": 6,
    "gold_price": 7,
}

FIRST_YEAR, LAST_YEAR = 1928, 2025


def main(workbook: str) -> None:
    df = pd.read_excel(workbook, sheet_name="Returns by year", header=None)
    years: list[int] = []
    series: dict[str, list[float]] = {key: [] for key in SERIES}

    for i in range(20, df.shape[0]):
        try:
            year = int(float(df.iloc[i, 0]))
        except (TypeError, ValueError):
            continue
        if not (FIRST_YEAR <= year <= LAST_YEAR):
            continue
        years.append(year)
        for key, column in SERIES.items():
            series[key].append(round(float(df.iloc[i, column]), 6))

    if years != list(range(FIRST_YEAR, LAST_YEAR + 1)):
        raise SystemExit(f"year rows are not contiguous: {years[:3]}…{years[-3:]}")

    inflation_sheet = pd.read_excel(workbook, sheet_name="Nominal vs Real Data", header=None)
    by_year: dict[int, float] = {}
    for i in range(1, inflation_sheet.shape[0]):
        try:
            by_year[int(float(inflation_sheet.iloc[i, 0]))] = round(
                float(inflation_sheet.iloc[i, 4]), 6
            )
        except (TypeError, ValueError):
            continue
    missing = [y for y in years if y not in by_year]
    if missing:
        raise SystemExit(f"inflation missing for {missing}")
    inflation = [by_year[y] for y in years]

    payload = {
        "meta": {
            "title": f"US asset-class annual returns, {FIRST_YEAR}-{LAST_YEAR}",
            "source": (
                "Aswath Damodaran, NYU Stern, Historical Returns on Stocks, Bonds and Bills: "
                f"{FIRST_YEAR}-{LAST_YEAR}"
            ),
            "url": "https://pages.stern.nyu.edu/~adamodar/pc/datasets/histretSP.xls",
            "workbook_date_updated": "2026-01-01",
            "retrieved_at": datetime.date.today().isoformat(),
            "units": "annual nominal total return as a decimal fraction (0.10 = 10%)",
            "notes": {
                "us_large_cap": "S&P 500 including dividends (pre-1957 backfilled with large-cap indices).",
                "us_small_cap": "Value-weighted bottom decile of US stocks (Ken French).",
                "t_bill_3m": "3-month US Treasury bill, average rate over the year.",
                "t_bond_10y": "Constant-maturity 10-year US Treasury bond total return.",
                "baa_corporate": "Moody's Baa corporate bond total return (investment-grade credit).",
                "real_estate_price": (
                    "Case-Shiller residential home PRICE appreciation only; excludes rental "
                    "income, so it is NOT a REIT total-return series."
                ),
                "gold_price": "Year-end gold price per ounce; no cash flow.",
                "inflation": "CPI-U, all urban consumers, not seasonally adjusted (annual % change).",
            },
            "usage_caveat": (
                "Historical US returns are backward-looking, survivorship-prone, and not a "
                "forecast. Real estate and gold are excluded from portfolio optimization "
                "because the source series omit cash flow."
            ),
        },
        "years": years,
        "series": series,
        "inflation": inflation,
    }

    out = pathlib.Path(__file__).resolve().parent.parent / "app" / "data" / "market_history.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1) + "\n")
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(years)} years)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
