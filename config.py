"""
config.py  [NEW FILE]
=====================
Central configuration for the Procurement Spend Forecasting project.
All paths, constants, and settings are defined here so every module
imports from one place — no more hard-coded strings scattered across files.
"""

from pathlib import Path

# ── Directory layout ──────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).resolve().parent
DATA_DIR    = BASE_DIR / "DATA"
OUTPUT_DIR  = BASE_DIR / "processed_data"
LOG_DIR     = BASE_DIR / "logs"
MODEL_DIR   = BASE_DIR / "models"

# ── Source data ───────────────────────────────────────────────────────────────
RAW_CSV     = DATA_DIR / "spend_analysis_dataset.csv"

# ── Output artefacts ──────────────────────────────────────────────────────────
CLEANED_CSV        = OUTPUT_DIR / "procurement_cleaned.csv"
CLEANED_XLSX       = OUTPUT_DIR / "procurement_cleaned.xlsx"
TIMESERIES_CSV     = OUTPUT_DIR / "procurement_timeseries.csv"
FORECAST_READY_CSV = OUTPUT_DIR / "procurement_forecast_ready.csv"

# ── PostgreSQL ────────────────────────────────────────────────────────────────
DB_URL = "postgresql://postgres:123456@localhost:5432/etl_db"

# Table names
TABLE_RAW        = "procurement_raw"
TABLE_CLEANED    = "procurement_cleaned"
TABLE_TIMESERIES = "procurement_timeseries"

# ── Date validation ───────────────────────────────────────────────────────────
# Any date strictly before this year is almost certainly a data-entry error.
MIN_VALID_YEAR = 2000
# Any date in the future (relative to today) is also invalid for historical
# spend analysis.  We resolve "today" at runtime, not here.

# ── Column renames (raw → canonical) ─────────────────────────────────────────
COLUMN_RENAMES = {
    "UnitPrice":    "Unit_Price",
    "PurchaseDate": "Order_Date",
    "TotalCost":    "Total_Spend",
}

# Columns that must be present after renaming
REQUIRED_COLUMNS = {
    "TransactionID",
    "ItemName",
    "Category",
    "Quantity",
    "Unit_Price",
    "Order_Date",
    "Supplier",
    "Buyer",
}

# ── Rolling-window sizes (days) ───────────────────────────────────────────────
ROLLING_WINDOWS = [7, 30, 90]

# ── Lag periods (days) ────────────────────────────────────────────────────────
LAG_PERIODS = [7, 14, 30]
