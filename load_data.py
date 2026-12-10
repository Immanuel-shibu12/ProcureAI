"""
load_data.py  [REFACTORED]
==========================
One-shot CSV ingest: read the raw spend CSV and push it to PostgreSQL
as the 'procurement_raw' staging table.

This script is intentionally minimal — it is the *first* step in the
pipeline and does not apply any cleaning or feature engineering.
Run main.py for the full ETL + feature-engineering pipeline.

Usage
-----
    python load_data.py
"""

from __future__ import annotations

import logging

import pandas as pd
from sqlalchemy import create_engine

from config import DB_URL, RAW_CSV, TABLE_RAW

logging.basicConfig(level=logging.INFO, format="%(levelname)-8s  %(message)s")
log = logging.getLogger(__name__)


def load_raw_csv() -> pd.DataFrame:
    """Read the raw CSV and return a DataFrame."""
    if not RAW_CSV.exists():
        raise FileNotFoundError(
            f"Raw data file not found: {RAW_CSV}\n"
            "Place 'spend_analysis_dataset.csv' inside the DATA/ directory."
        )
    df = pd.read_csv(RAW_CSV)
    log.info("CSV loaded successfully: %d rows, %d columns", *df.shape)
    log.info("Columns: %s", list(df.columns))
    return df


def upload_to_postgres(df: pd.DataFrame) -> None:
    """Upload *df* to the PostgreSQL staging table, replacing any prior data."""
    engine = create_engine(DB_URL, pool_pre_ping=True)
    df.to_sql(TABLE_RAW, engine, if_exists="replace", index=False)
    log.info("Uploaded %d rows → table '%s'", len(df), TABLE_RAW)


def main() -> None:
    df = load_raw_csv()
    print(df.head())
    upload_to_postgres(df)
    log.info("Done. Run main.py to clean, validate, and engineer features.")


if __name__ == "__main__":
    main()
