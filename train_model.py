"""
train_model.py
==============
Trains forecasting models (Naive, Ridge, RandomForest, LightGBM, plus optional
Prophet and SARIMAX) using a chronological 70/15/15 train/val/test split,
evaluates MAE, RMSE, and R², and saves the best model to disk.

Run after main.py:
    python train_model.py
"""

from __future__ import annotations

import logging
import pickle

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from config import FORECAST_READY_CSV, MODEL_DIR

logging.basicConfig(level=logging.INFO, format="%(levelname)-8s  %(message)s")
log = logging.getLogger(__name__)

MODEL_PATH = MODEL_DIR / "lightgbm_model.pkl"
FEATURES_PATH = MODEL_DIR / "feature_columns.pkl"

# Strictly causal / prior-known features (excludes same-day Num_Orders & Avg_Unit_Price)
FEATURE_COLS = [
    "Year", "Quarter", "Month", "Week", "Day_of_Week", "Day_of_Year",
    "Is_Weekend", "Is_Month_Start", "Is_Month_End",
    "Is_Quarter_Start", "Is_Quarter_End", "Trend",
    "Spend_Lag_7d", "Spend_Lag_14d", "Spend_Lag_30d",
    "Rolling_Mean_7d", "Rolling_Mean_30d", "Rolling_Mean_90d",
    "Rolling_Std_7d", "Rolling_Std_30d", "Rolling_Std_90d",
    "Rolling_Sum_7d", "Rolling_Sum_30d", "Rolling_Sum_90d",
    "Rolling_Max_7d", "Rolling_Max_30d", "Rolling_Max_90d",
    "Rolling_Min_7d", "Rolling_Min_30d", "Rolling_Min_90d",
]
TARGET = "Total_Spend"


def load_data() -> pd.DataFrame:
    if not FORECAST_READY_CSV.exists():
        raise FileNotFoundError("Run main.py first to generate the forecast-ready dataset.")
    df = pd.read_csv(FORECAST_READY_CSV, parse_dates=["Date"])
    df = df.sort_values("Date").reset_index(drop=True)
    log.info("Loaded %d rows for model training", len(df))
    return df


def train_val_test_split_ts(
    df: pd.DataFrame,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Chronological 3-way split (train / val / test) to prevent data leakage."""
    n = len(df)
    i1 = int(n * train_ratio)
    i2 = int(n * (train_ratio + val_ratio))
    return df.iloc[:i1].copy(), df.iloc[i1:i2].copy(), df.iloc[i2:].copy()


def eval_metrics(y_true: pd.Series | np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "MAE": float(mean_absolute_error(y_true, y_pred)),
        "RMSE": float(root_mean_squared_error(y_true, y_pred)),
        "R2": float(r2_score(y_true, y_pred)),
    }


def naive_forecast(train_val: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Predict the last known value for every future step."""
    return np.full(len(test), float(train_val[TARGET].iloc[-1]))


def train_lightgbm(
    train: pd.DataFrame,
    val: pd.DataFrame,
    test: pd.DataFrame,
    available: list[str],
):
    import lightgbm as lgb

    model = lgb.LGBMRegressor(
        n_estimators=500,
        learning_rate=0.05,
        num_leaves=31,
        random_state=42,
        verbose=-1,
    )
    model.fit(
        train[available],
        train[TARGET],
        eval_set=[(val[available], val[TARGET])],
        callbacks=[lgb.early_stopping(50, verbose=False)],
    )
    preds = model.predict(test[available])
    return model, eval_metrics(test[TARGET], preds)


def compare_models(df: pd.DataFrame) -> tuple[pd.DataFrame, object, list[str]]:
    train, val, test = train_val_test_split_ts(df)
    train_val = pd.concat([train, val], ignore_index=True)
    available = [c for c in FEATURE_COLS if c in df.columns]

    rows: list[dict[str, object]] = []
    trained_models: dict[str, tuple[object, float]] = {}

    # 1. Naive baseline
    naive_m = eval_metrics(test[TARGET], naive_forecast(train_val, test))
    rows.append({"Model": "Naive", **naive_m})

    # 2. Ridge Regression
    ridge = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
    ridge.fit(train_val[available], train_val[TARGET])
    ridge_m = eval_metrics(test[TARGET], ridge.predict(test[available]))
    rows.append({"Model": "Ridge", **ridge_m})
    trained_models["Ridge"] = (ridge, ridge_m["MAE"])

    # 3. Random Forest
    rf = RandomForestRegressor(n_estimators=200, max_depth=10, random_state=42, n_jobs=-1)
    rf.fit(train_val[available], train_val[TARGET])
    rf_m = eval_metrics(test[TARGET], rf.predict(test[available]))
    rows.append({"Model": "RandomForest", **rf_m})
    trained_models["RandomForest"] = (rf, rf_m["MAE"])

    # 4. LightGBM (early stopping strictly on validation set, evaluated on held-out test set)
    lgbm_model, lgbm_m = train_lightgbm(train, val, test, available)
    rows.append({"Model": "LightGBM", **lgbm_m})
    trained_models["LightGBM"] = (lgbm_model, lgbm_m["MAE"])

    # Optional: Prophet
    try:
        from prophet import Prophet
        p_df = train_val[["Date", TARGET]].rename(columns={"Date": "ds", TARGET: "y"})
        m = Prophet(yearly_seasonality=True, weekly_seasonality=True, daily_seasonality=False)
        m.fit(p_df)
        future = m.make_future_dataframe(periods=len(test), freq="D")
        p_preds = m.predict(future)["yhat"].iloc[-len(test):].values
        rows.append({"Model": "Prophet", **eval_metrics(test[TARGET], p_preds)})
    except Exception as exc:
        log.warning("Prophet skipped: %s", exc)

    # Optional: SARIMAX
    try:
        from statsmodels.tsa.statespace.sarimax import SARIMAX
        sm = SARIMAX(train_val[TARGET], order=(1, 1, 1), seasonal_order=(1, 1, 1, 7))
        sm_fit = sm.fit(disp=False)
        sm_preds = sm_fit.forecast(steps=len(test))
        rows.append({"Model": "SARIMAX", **eval_metrics(test[TARGET], sm_preds)})
    except Exception as exc:
        log.warning("SARIMAX skipped: %s", exc)

    comp_df = pd.DataFrame(rows).sort_values("MAE").reset_index(drop=True)
    best_name = min(trained_models, key=lambda k: trained_models[k][1])
    best_model = trained_models[best_name][0]
    log.info("Best deployable model: %s (MAE=%.2f)", best_name, trained_models[best_name][1])
    return comp_df, best_model, available


def save_model(model: object, feat_cols: list[str]) -> None:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with open(MODEL_PATH, "wb") as f:
        pickle.dump(model, f)
    with open(FEATURES_PATH, "wb") as f:
        pickle.dump(feat_cols, f)
    log.info("Model saved → %s", MODEL_PATH)


def main() -> None:
    df = load_data()
    comp_df, best_model, feat_cols = compare_models(df)

    print("\n" + "─" * 56)
    print("MODEL COMPARISON (70/15/15 Chronological Split)")
    print("─" * 56)
    print(comp_df.to_string(index=False))
    print("─" * 56 + "\n")

    save_model(best_model, feat_cols)
    comp_df.to_csv(MODEL_DIR / "model_comparison.csv", index=False)
    log.info("Comparison saved → models/model_comparison.csv")


if __name__ == "__main__":
    main()
