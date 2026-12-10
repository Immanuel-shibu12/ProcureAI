"""
main.py  [REFACTORED]
=====================
Procurement Spend Forecasting — main ETL + feature-engineering pipeline.

Pipeline stages
---------------
1.  load_dataset        – read the raw CSV
2.  clean_dataset       – rename columns, validate types, fill gaps
3.  validate_dates      – remove rows whose Order_Date is impossible
                          (year < MIN_VALID_YEAR OR date > today)
4.  build_timeseries    – aggregate to a daily spend series
5.  engineer_features   – add all time-series features required for
                          forecasting (lags, rolling stats, trend, …)
6.  save_outputs        – write CSV, Excel, and log a summary
7.  print_analysis      – console diagnostics
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from config import (
    BASE_DIR,
    CLEANED_CSV,
    CLEANED_XLSX,
    COLUMN_RENAMES,
    FORECAST_READY_CSV,
    LAG_PERIODS,
    LOG_DIR,
    MIN_VALID_YEAR,
    OUTPUT_DIR,
    RAW_CSV,
    REQUIRED_COLUMNS,
    ROLLING_WINDOWS,
    TIMESERIES_CSV,
)

# ── Logging setup ─────────────────────────────────────────────────────────────
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_DIR / "pipeline.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Load
# ─────────────────────────────────────────────────────────────────────────────

def load_dataset(path: Path = RAW_CSV) -> pd.DataFrame:
    """Read the raw CSV from *path* and return a DataFrame."""
    if not path.exists():
        raise FileNotFoundError(f"Dataset not found: {path}")
    df = pd.read_csv(path)
    log.info("Loaded %d rows from %s", len(df), path.name)
    return df


# ─────────────────────────────────────────────────────────────────────────────
# 2. Clean
# ─────────────────────────────────────────────────────────────────────────────

def clean_dataset(df: pd.DataFrame) -> pd.DataFrame:
    """
    • Rename columns to canonical names
    • Verify required columns are present
    • Coerce numeric / datetime columns
    • Fill or drop missing values
    • Remove exact duplicate rows
    """
    df = df.rename(columns=COLUMN_RENAMES).copy()

    missing = REQUIRED_COLUMNS.difference(df.columns)
    if missing:
        raise ValueError(f"Dataset is missing required columns: {', '.join(sorted(missing))}")

    # ── De-duplicate ──────────────────────────────────────────────────────────
    before = len(df)
    df = df.drop_duplicates()
    log.info("Removed %d duplicate rows", before - len(df))

    # ── Coerce numeric columns ────────────────────────────────────────────────
    df["Quantity"]   = pd.to_numeric(df["Quantity"],   errors="coerce")
    df["Unit_Price"] = pd.to_numeric(df["Unit_Price"], errors="coerce")

    # Fill numeric NaNs with column mean (computed on valid values only)
    df["Quantity"]   = df["Quantity"].fillna(df["Quantity"].mean())
    df["Unit_Price"] = df["Unit_Price"].fillna(df["Unit_Price"].mean())

    # ── Fill categorical NaNs ─────────────────────────────────────────────────
    for col in ("Supplier", "Category", "Buyer", "ItemName"):
        if col in df.columns:
            df[col] = df[col].fillna("Unknown")

    # ── Parse Order_Date — intentionally lenient here; validate_dates() is
    #    strict so we parse everything and quarantine bad rows in that step.
    df["Order_Date"] = pd.to_datetime(df["Order_Date"], errors="coerce")

    # ── Derived monetary column ───────────────────────────────────────────────
    df["Total_Spend"] = df["Quantity"] * df["Unit_Price"]

    log.info("Dataset after cleaning: %d rows", len(df))
    return df


# ─────────────────────────────────────────────────────────────────────────────
# 3. Date validation  ← NEW
# ─────────────────────────────────────────────────────────────────────────────

def validate_dates(df: pd.DataFrame) -> pd.DataFrame:
    """
    Remove rows whose Order_Date is:
      - NaT  (could not be parsed at all)
      - year < MIN_VALID_YEAR  (e.g. the notorious "2824" entry)
      - date > today           (future dates have no business being in
                                historical spend data)

    Invalid rows are logged so they can be investigated.
    """
    today = pd.Timestamp.now().normalize()  # midnight today, local time

    nat_mask    = df["Order_Date"].isna()
    past_mask   = df["Order_Date"].dt.year < MIN_VALID_YEAR
    future_mask = df["Order_Date"] > today

    invalid_mask = nat_mask | past_mask | future_mask

    n_nat    = nat_mask.sum()
    n_past   = past_mask.sum()
    n_future = future_mask.sum()
    n_total  = invalid_mask.sum()

    if n_nat:
        log.warning("Dropping %d rows: Order_Date could not be parsed (NaT)", n_nat)
    if n_past:
        bad_years = df.loc[past_mask, "Order_Date"].dt.year.unique().tolist()
        log.warning(
            "Dropping %d rows with Order_Date year < %d  (found years: %s)",
            n_past, MIN_VALID_YEAR, bad_years,
        )
    if n_future:
        log.warning(
            "Dropping %d rows with Order_Date > today (%s)",
            n_future, today.date(),
        )

    if n_total:
        log.warning("Total invalid-date rows removed: %d", n_total)

    valid_df = df[~invalid_mask].copy()

    # Verify the timeline is now sane
    if not valid_df.empty:
        min_date = valid_df["Order_Date"].min().date()
        max_date = valid_df["Order_Date"].max().date()
        log.info("Date range after validation: %s  →  %s", min_date, max_date)

    return valid_df


# ─────────────────────────────────────────────────────────────────────────────
# 4. Time-series aggregation  ← NEW
# ─────────────────────────────────────────────────────────────────────────────

def build_timeseries(df: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate the transaction-level data to a *daily* spend series.

    Returns a DataFrame indexed by date with one row per day containing:
      - Total_Spend   : sum of spend for that day
      - Num_Orders    : count of transactions
      - Avg_Unit_Price: mean unit price across transactions
      - Unique_Suppliers / Unique_Categories
    """
    daily = (
        df.groupby(df["Order_Date"].dt.normalize())
        .agg(
            Total_Spend       = ("Total_Spend",  "sum"),
            Num_Orders        = ("TransactionID", "count"),
            Avg_Unit_Price    = ("Unit_Price",    "mean"),
            Unique_Suppliers  = ("Supplier",      "nunique"),
            Unique_Categories = ("Category",      "nunique"),
        )
        .reset_index()
        .rename(columns={"Order_Date": "Date"})
        .sort_values("Date")
    )

    # Fill the calendar gaps with zeros so the series is continuous
    date_range = pd.date_range(daily["Date"].min(), daily["Date"].max(), freq="D")
    daily = (
        daily.set_index("Date")
        .reindex(date_range, fill_value=0)
        .rename_axis("Date")
        .reset_index()
    )

    log.info(
        "Time-series: %d daily records from %s to %s",
        len(daily), daily["Date"].min().date(), daily["Date"].max().date(),
    )
    return daily


# ─────────────────────────────────────────────────────────────────────────────
# 5. Feature engineering  ← NEW
# ─────────────────────────────────────────────────────────────────────────────

def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add all features required for time-series forecasting:

    Calendar features
    -----------------
    Year, Quarter, Month, Week, Day_of_Week, Day_of_Year,
    Is_Weekend, Is_Month_Start, Is_Month_End, Is_Quarter_Start,
    Is_Quarter_End

    Lag features  (LAG_PERIODS defined in config)
    ------------------------------------------------
    Spend_Lag_7d, Spend_Lag_14d, Spend_Lag_30d

    Rolling statistics  (ROLLING_WINDOWS defined in config)
    ---------------------------------------------------------
    Rolling_Mean_7d / 30d / 90d
    Rolling_Std_7d  / 30d / 90d
    Rolling_Sum_7d  / 30d / 90d
    Rolling_Max_7d  / 30d / 90d
    Rolling_Min_7d  / 30d / 90d

    Trend feature
    -------------
    Trend  — integer count of days elapsed since the first date
             (captures long-run upward / downward drift)
    """
    df = df.copy().sort_values("Date").reset_index(drop=True)

    # ── Calendar ──────────────────────────────────────────────────────────────
    dt = df["Date"].dt
    df["Year"]             = dt.year
    df["Quarter"]          = dt.quarter
    df["Month"]            = dt.month
    df["Week"]             = dt.isocalendar().week.astype(int)
    df["Day_of_Week"]      = dt.dayofweek          # 0 = Monday … 6 = Sunday
    df["Day_of_Year"]      = dt.dayofyear
    df["Is_Weekend"]       = (dt.dayofweek >= 5).astype(int)
    df["Is_Month_Start"]   = dt.is_month_start.astype(int)
    df["Is_Month_End"]     = dt.is_month_end.astype(int)
    df["Is_Quarter_Start"] = dt.is_quarter_start.astype(int)
    df["Is_Quarter_End"]   = dt.is_quarter_end.astype(int)

    # ── Trend ─────────────────────────────────────────────────────────────────
    df["Trend"] = (df["Date"] - df["Date"].min()).dt.days

    # ── Lag features ─────────────────────────────────────────────────────────
    for lag in LAG_PERIODS:
        df[f"Spend_Lag_{lag}d"] = df["Total_Spend"].shift(lag)

    # ── Rolling features ─────────────────────────────────────────────────────
    for window in ROLLING_WINDOWS:
        rolled = df["Total_Spend"].rolling(window=window, min_periods=1)
        df[f"Rolling_Mean_{window}d"] = rolled.mean()
        df[f"Rolling_Std_{window}d"]  = rolled.std().fillna(0)
        df[f"Rolling_Sum_{window}d"]  = rolled.sum()
        df[f"Rolling_Max_{window}d"]  = rolled.max()
        df[f"Rolling_Min_{window}d"]  = rolled.min()

    # NaNs introduced by the earliest lag rows — these are expected at the
    # beginning of the series. Fill with 0 so the file loads cleanly; models
    # should be told to skip these warm-up rows if needed.
    lag_cols = [c for c in df.columns if "Lag_" in c]
    df[lag_cols] = df[lag_cols].fillna(0)

    log.info("Feature engineering complete. Final dataset shape: %s", df.shape)
    return df


# ─────────────────────────────────────────────────────────────────────────────
# 6. Save outputs
# ─────────────────────────────────────────────────────────────────────────────

def save_outputs(
    cleaned_df: pd.DataFrame,
    timeseries_df: pd.DataFrame,
    forecast_df: pd.DataFrame,
) -> None:
    """Write all three datasets to CSV (and XLSX for the cleaned set)."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    cleaned_df.to_csv(CLEANED_CSV, index=False)
    log.info("Saved cleaned dataset  → %s", CLEANED_CSV)

    timeseries_df.to_csv(TIMESERIES_CSV, index=False)
    log.info("Saved time-series      → %s", TIMESERIES_CSV)

    forecast_df.to_csv(FORECAST_READY_CSV, index=False)
    log.info("Saved forecast-ready   → %s", FORECAST_READY_CSV)

    try:
        cleaned_df.to_excel(CLEANED_XLSX, index=False)
        log.info("Saved Excel workbook   → %s", CLEANED_XLSX)
    except ImportError:
        log.warning("openpyxl not installed — skipping .xlsx export")


# ─────────────────────────────────────────────────────────────────────────────
# 7. Console diagnostics
# ─────────────────────────────────────────────────────────────────────────────

def print_analysis(cleaned_df: pd.DataFrame, forecast_df: pd.DataFrame) -> None:
    """Print a structured summary to stdout."""
    sep = "─" * 60

    print(f"\n{sep}")
    print("CLEANED TRANSACTION DATASET")
    print(sep)
    print(f"Shape : {cleaned_df.shape}")
    print(f"Date range : {cleaned_df['Order_Date'].min().date()}  →  {cleaned_df['Order_Date'].max().date()}")
    print(f"\nTotal Spend : {cleaned_df['Total_Spend'].sum():,.2f}")

    print(f"\nSpend by Category:")
    print(
        cleaned_df.groupby("Category")["Total_Spend"]
        .sum()
        .sort_values(ascending=False)
        .to_string()
    )

    print(f"\nSpend by Supplier (top 10):")
    print(
        cleaned_df.groupby("Supplier")["Total_Spend"]
        .sum()
        .sort_values(ascending=False)
        .head(10)
        .to_string()
    )

    print(f"\n{sep}")
    print("FORECAST-READY TIME-SERIES DATASET")
    print(sep)
    print(f"Shape  : {forecast_df.shape}")
    print(f"Columns: {list(forecast_df.columns)}")
    print(f"\nSample (first 5 rows):")
    print(forecast_df.head().to_string(index=False))
    print(f"\nMissing values:\n{forecast_df.isnull().sum()[forecast_df.isnull().sum() > 0].to_string()}")
    print(sep)


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    log.info("=== Procurement Spend Forecasting Pipeline START ===")

    # 1 — Load
    raw_df = load_dataset()

    # 2 — Clean
    cleaned_df = clean_dataset(raw_df)

    # 3 — Validate dates  ← fixes the "2824" issue and future-date issues
    cleaned_df = validate_dates(cleaned_df)

    # 4 — Daily time-series
    timeseries_df = build_timeseries(cleaned_df)

    # 5 — Feature engineering
    forecast_df = engineer_features(timeseries_df)

    # 6 — Save all outputs
    save_outputs(cleaned_df, timeseries_df, forecast_df)

    # 7 — Console summary
    print_analysis(cleaned_df, forecast_df)

    log.info("=== Pipeline COMPLETE ===")


if __name__ == "__main__":
    main()
