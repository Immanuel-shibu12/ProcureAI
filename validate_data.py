"""
validate_data.py  [NEW FILE]
============================
Standalone data-quality audit script.

Run this at any point to get a clear picture of date anomalies,
missing values, and statistical outliers **before** feeding data
into the forecasting pipeline.

Usage
-----
    python validate_data.py
"""

from __future__ import annotations

import logging

import pandas as pd

from config import MIN_VALID_YEAR, RAW_CSV

logging.basicConfig(level=logging.INFO, format="%(levelname)-8s  %(message)s")
log = logging.getLogger(__name__)

SEP = "─" * 65


def audit(path=RAW_CSV) -> pd.DataFrame:
    """Run a full quality audit on the raw CSV and return the report."""
    if not path.exists():
        raise FileNotFoundError(path)

    df = pd.read_csv(path)
    log.info("Loaded %d rows for audit", len(df))

    today = pd.Timestamp.now().normalize()

    # ── Parse Order_Date ─────────────────────────────────────────────────────
    date_col = None
    for candidate in ("PurchaseDate", "Order_Date"):
        if candidate in df.columns:
            date_col = candidate
            break

    if date_col is None:
        log.error("No date column found in the dataset!")
        return df

    df["_parsed_date"] = pd.to_datetime(df[date_col], errors="coerce")

    # ── Categorise each row ───────────────────────────────────────────────────
    nat_mask    = df["_parsed_date"].isna()
    past_mask   = (~nat_mask) & (df["_parsed_date"].dt.year < MIN_VALID_YEAR)
    future_mask = (~nat_mask) & (df["_parsed_date"] > today)
    valid_mask  = ~(nat_mask | past_mask | future_mask)

    print(f"\n{SEP}")
    print("DATE AUDIT REPORT")
    print(f"{SEP}")
    print(f"Total rows              : {len(df):>8,}")
    print(f"Valid dates             : {valid_mask.sum():>8,}")
    print(f"  NaT (unparseable)     : {nat_mask.sum():>8,}")
    print(f"  Year < {MIN_VALID_YEAR}           : {past_mask.sum():>8,}")
    if past_mask.any():
        bad_years = df.loc[past_mask, "_parsed_date"].dt.year.value_counts()
        for yr, cnt in bad_years.items():
            print(f"      year {yr}: {cnt} rows")
    print(f"  Future dates          : {future_mask.sum():>8,}")
    if future_mask.any():
        print(
            f"      earliest future date : "
            f"{df.loc[future_mask, '_parsed_date'].min().date()}"
        )
    print(f"{SEP}")

    # ── Valid date range ──────────────────────────────────────────────────────
    if valid_mask.any():
        valid_dates = df.loc[valid_mask, "_parsed_date"]
        print(f"Valid date range: {valid_dates.min().date()}  →  {valid_dates.max().date()}")
        print(f"Span            : {(valid_dates.max() - valid_dates.min()).days} days")

    # ── Missing values ────────────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("MISSING VALUES BY COLUMN")
    print(f"{SEP}")
    miss = df.drop(columns=["_parsed_date"]).isnull().sum()
    for col, n in miss[miss > 0].items():
        pct = 100 * n / len(df)
        print(f"  {col:<30} {n:>6,} missing  ({pct:.1f}%)")
    if miss.sum() == 0:
        print("  None ✓")

    # ── Numeric outliers ──────────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("NUMERIC SUMMARY")
    print(f"{SEP}")
    numeric_cols = ["Quantity", "UnitPrice", "TotalCost"]
    present = [c for c in numeric_cols if c in df.columns]
    if present:
        print(df[present].describe().to_string())

    print(f"{SEP}\n")
    return df


if __name__ == "__main__":
    audit()
