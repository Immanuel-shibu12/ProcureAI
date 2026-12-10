"""Automated tests for ProcureAI ETL, ML, anomaly detection, and API routes."""

from __future__ import annotations

import unittest
import pandas as pd
from starlette.testclient import TestClient

from app import app, build_sys_prompt, cache, detect_anomalies, predict_spend
from main import build_timeseries, clean_dataset, engineer_features, validate_dates
from train_model import FEATURE_COLS, train_val_test_split_ts


class ProcureAITests(unittest.TestCase):
    def test_etl_date_validation_and_features(self) -> None:
        raw = pd.DataFrame([
            {
                "TransactionID": "T1",
                "ItemName": "Laptop",
                "Category": "Electronics",
                "Quantity": 2,
                "UnitPrice": 500.0,
                "PurchaseDate": "2024-05-10",
                "Supplier": "TechMart Inc.",
                "Buyer": "Alice",
            },
            {
                "TransactionID": "T2",
                "ItemName": "Laptop",
                "Category": "Electronics",
                "Quantity": 1,
                "UnitPrice": 500.0,
                "PurchaseDate": "1824-01-01",
                "Supplier": "TechMart Inc.",
                "Buyer": "Alice",
            },
            {
                "TransactionID": "T3",
                "ItemName": "Laptop",
                "Category": "Electronics",
                "Quantity": 1,
                "UnitPrice": 500.0,
                "PurchaseDate": "2099-01-01",
                "Supplier": "TechMart Inc.",
                "Buyer": "Alice",
            },
        ])
        cleaned = validate_dates(clean_dataset(raw))
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(float(cleaned.iloc[0]["Total_Spend"]), 1000.0)

        ts = build_timeseries(cleaned)
        feat = engineer_features(ts)
        self.assertFalse(feat.isnull().any().any())
        for col in FEATURE_COLS:
            self.assertIn(col, feat.columns)

    def test_no_same_day_leakage_in_feature_cols(self) -> None:
        self.assertNotIn("Num_Orders", FEATURE_COLS)
        self.assertNotIn("Avg_Unit_Price", FEATURE_COLS)

    def test_three_way_chronological_split(self) -> None:
        df = pd.DataFrame({"Date": pd.date_range("2024-01-01", periods=100, freq="D")})
        tr, va, te = train_val_test_split_ts(df)
        self.assertEqual(len(tr) + len(va) + len(te), 100)
        self.assertLess(tr["Date"].max(), va["Date"].min())
        self.assertLess(va["Date"].max(), te["Date"].min())

    def test_monthly_forecast_rollout_and_anomalies(self) -> None:
        df_c = cache.get_cleaned()
        df_f = cache.get_forecast()
        model, feat_cols = cache.get_model()
        self.assertIsNotNone(df_c)
        self.assertIsNotNone(df_f)
        self.assertIsNotNone(model)

        pred = predict_spend(model, feat_cols, df_f, 2027, 1)
        self.assertIsNotNone(pred)
        # Monthly rollout across 31 days should be realistic monthly spend (>> single-day ~4k)
        self.assertGreater(pred, 40000.0)

        anom = detect_anomalies(df_c)
        self.assertGreater(anom["count"], 0)
        self.assertTrue(len(anom["top"]) > 0)

        sys_p = build_sys_prompt(df_c, df_f, model, feat_cols)
        self.assertIn("Yearly Spend:", sys_p)
        self.assertIn("Isolation Forest Anomalies:", sys_p)

    def test_api_endpoints(self) -> None:
        client = TestClient(app)
        for path in [
            "/",
            "/static/styles.css",
            "/static/app.js",
            "/api/overview",
            "/api/dashboard?year=2027&month=1&predict=1",
            "/api/data/transactions?category=Electronics&supplier=All",
            "/api/data/forecast",
            "/api/model",
        ]:
            resp = client.get(path)
            self.assertEqual(resp.status_code, 200, msg=f"Failed route {path}")

        dash = client.get("/api/dashboard?year=2027&month=1&predict=1").json()
        self.assertIn("anomalies", dash)
        self.assertGreater(dash["forecast"]["pred_val"], 40000.0)

        mdl = client.get("/api/model").json()
        self.assertGreaterEqual(len(mdl["comparison"]), 4)
        self.assertIsNotNone(mdl["comparison"][0]["rmse"])
        self.assertIsNotNone(mdl["comparison"][0]["r2"])


if __name__ == "__main__":
    unittest.main()
