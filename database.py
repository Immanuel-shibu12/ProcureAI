"""
database.py  [REFACTORED]
=========================
PostgreSQL interaction layer for the Procurement Spend Forecasting project.

Responsibilities
----------------
• verify_connection   – sanity-check the DB is reachable before any DML
• push_all_tables     – upload all three datasets (raw, cleaned, forecast-ready)
• pull_table          – retrieve any table as a DataFrame for inspection
• describe_schema     – print column info for every managed table
"""

from __future__ import annotations

import logging

import pandas as pd
from sqlalchemy import create_engine, inspect, text

from config import (
    CLEANED_CSV,
    DB_URL,
    FORECAST_READY_CSV,
    TABLE_CLEANED,
    TABLE_RAW,
    TABLE_TIMESERIES,
    TIMESERIES_CSV,
)

log = logging.getLogger(__name__)


# ── Engine factory ────────────────────────────────────────────────────────────

def _get_engine():
    """Return a SQLAlchemy engine; raises on connection failure."""
    engine = create_engine(DB_URL, pool_pre_ping=True)
    return engine


# ─────────────────────────────────────────────────────────────────────────────
# Public helpers
# ─────────────────────────────────────────────────────────────────────────────

def verify_connection() -> bool:
    """Return True if the database is reachable, False otherwise."""
    try:
        engine = _get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        log.info("Database connection verified ✓")
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("Cannot connect to database: %s", exc)
        return False


def push_all_tables(
    raw_df: pd.DataFrame | None = None,
    cleaned_df: pd.DataFrame | None = None,
    forecast_df: pd.DataFrame | None = None,
) -> None:
    """
    Upload up to three DataFrames to PostgreSQL.

    If a DataFrame is None, the function tries to load the corresponding CSV
    from the processed_data folder so the caller doesn't have to pass everything.
    """
    engine = _get_engine()

    # Fall back to loading from disk when not passed in memory
    if raw_df is None and cleaned_df is None and forecast_df is None:
        log.info("No DataFrames supplied — loading from saved CSVs …")
        try:
            cleaned_df  = pd.read_csv(CLEANED_CSV,       parse_dates=["Order_Date"])
            forecast_df = pd.read_csv(FORECAST_READY_CSV, parse_dates=["Date"])
        except FileNotFoundError as exc:
            raise RuntimeError(
                "Run main.py first to generate the processed CSV files, "
                "then re-run database.py."
            ) from exc

    _upload(engine, raw_df,      TABLE_RAW,        "raw transaction data")
    _upload(engine, cleaned_df,  TABLE_CLEANED,    "cleaned transaction data")
    _upload(engine, forecast_df, TABLE_TIMESERIES, "forecast-ready time-series")


def pull_table(table_name: str, limit: int | None = 10) -> pd.DataFrame:
    """
    Pull *limit* rows from *table_name* and return a DataFrame.
    Pass limit=None to retrieve the entire table.
    """
    engine = _get_engine()
    query  = f"SELECT * FROM {table_name}"  # noqa: S608
    if limit is not None:
        query += f" LIMIT {limit}"

    df = pd.read_sql(query, engine)
    log.info("Retrieved %d rows from '%s'", len(df), table_name)
    return df


def describe_schema() -> None:
    """Print column names and dtypes for every managed table."""
    engine    = _get_engine()
    inspector = inspect(engine)
    tables    = [TABLE_RAW, TABLE_CLEANED, TABLE_TIMESERIES]

    print("\n" + "─" * 60)
    print("POSTGRESQL SCHEMA SUMMARY")
    print("─" * 60)
    for tbl in tables:
        if inspector.has_table(tbl):
            cols = inspector.get_columns(tbl)
            print(f"\n  [{tbl}]  ({len(cols)} columns)")
            for col in cols:
                print(f"    {col['name']:<30} {str(col['type'])}")
        else:
            print(f"\n  [{tbl}]  ← table does not exist yet")
    print("─" * 60)


# ── Internal helper ───────────────────────────────────────────────────────────

def _upload(engine, df: pd.DataFrame | None, table: str, label: str) -> None:
    if df is None:
        log.debug("Skipping '%s' — no data supplied", table)
        return

    df.to_sql(table, engine, if_exists="replace", index=False)
    log.info("Uploaded %d rows → '%s'  (%s)", len(df), table, label)


# ─────────────────────────────────────────────────────────────────────────────
# Run standalone: upload + display a quick preview
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s  %(message)s")

    if not verify_connection():
        raise SystemExit("Database unreachable — check DB_URL in config.py")

    push_all_tables()
    describe_schema()

    print("\nSample from forecast-ready time-series:")
    print(pull_table(TABLE_TIMESERIES, limit=5).to_string(index=False))
