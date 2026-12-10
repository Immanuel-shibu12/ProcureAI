"""
app.py — ProcureAI Localhost Web Server (Starlette + Uvicorn)
"""
from __future__ import annotations

import calendar
import io
import os
import pickle
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import uvicorn
from dotenv import load_dotenv
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from config import (
    BASE_DIR,
    CLEANED_CSV,
    DATA_DIR,
    FORECAST_READY_CSV,
    MODEL_DIR,
    TABLE_CLEANED,
    TABLE_TIMESERIES,
)
from database import _get_engine, pull_table, verify_connection

warnings.filterwarnings("ignore")
load_dotenv()

STATIC_DIR = BASE_DIR / "static"
MODEL_PATH = MODEL_DIR / "lightgbm_model.pkl"
FEATURES_PATH = MODEL_DIR / "feature_columns.pkl"
COMPARISON_PATH = MODEL_DIR / "model_comparison.csv"

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


class AppCache:
    """In-memory cache backed primarily by PostgreSQL with CSV fallback."""

    def __init__(self) -> None:
        self.cleaned: pd.DataFrame | None = None
        self.forecast: pd.DataFrame | None = None
        self.model: Any = None
        self.features: list[str] | None = None
        self.data_source: str = "PostgreSQL"

    def get_cleaned(self) -> pd.DataFrame | None:
        if self.cleaned is None:
            try:
                df = pull_table(TABLE_CLEANED, limit=None)
                if not df.empty:
                    df["Order_Date"] = pd.to_datetime(df["Order_Date"])
                    self.cleaned = df
                    self.data_source = "PostgreSQL"
                    return self.cleaned
            except Exception:
                pass
            if CLEANED_CSV.exists():
                self.cleaned = pd.read_csv(CLEANED_CSV, parse_dates=["Order_Date"])
                self.data_source = "CSV"
        return self.cleaned

    def get_forecast(self) -> pd.DataFrame | None:
        if self.forecast is None:
            try:
                df = pull_table(TABLE_TIMESERIES, limit=None)
                if not df.empty:
                    df["Date"] = pd.to_datetime(df["Date"])
                    self.forecast = df
                    return self.forecast
            except Exception:
                pass
            if FORECAST_READY_CSV.exists():
                self.forecast = pd.read_csv(FORECAST_READY_CSV, parse_dates=["Date"])
        return self.forecast

    def get_model(self) -> tuple[Any, list[str] | None]:
        if self.model is None and MODEL_PATH.exists() and FEATURES_PATH.exists():
            with open(MODEL_PATH, "rb") as f:
                self.model = pickle.load(f)
            with open(FEATURES_PATH, "rb") as f:
                self.features = pickle.load(f)
        return self.model, self.features

    def clear_data(self) -> None:
        self.cleaned = None
        self.forecast = None

    def clear_all(self) -> None:
        self.clear_data()
        self.model = None
        self.features = None


cache = AppCache()


def get_groq_key() -> str:
    load_dotenv(override=True)
    return os.getenv("GROQ_API_KEY", "").strip()


def fmt(v: float | int | None) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "N/A"
    if v >= 1e7:
        return f"Rs {v / 1e7:.2f} Cr"
    if v >= 1e5:
        return f"Rs {v / 1e5:.2f}L"
    if v >= 1e3:
        return f"Rs {v / 1e3:.1f}k"
    return f"Rs {v:,.0f}"


def _build_day_features(dt: pd.Timestamp, first_date: pd.Timestamp, history: list[float]) -> dict[str, float]:
    """Build strictly causal calendar, trend, lag, and rolling features for one day."""
    row: dict[str, float] = {
        "Year": float(dt.year),
        "Quarter": float((dt.month - 1) // 3 + 1),
        "Month": float(dt.month),
        "Week": float(int(dt.isocalendar()[1])),
        "Day_of_Week": float(dt.dayofweek),
        "Day_of_Year": float(dt.dayofyear),
        "Is_Weekend": float(int(dt.dayofweek >= 5)),
        "Is_Month_Start": float(int(dt.is_month_start)),
        "Is_Month_End": float(int(dt.is_month_end)),
        "Is_Quarter_Start": float(int(dt.is_quarter_start)),
        "Is_Quarter_End": float(int(dt.is_quarter_end)),
        "Trend": float((dt - first_date).days),
    }
    for lag in (7, 14, 30):
        row[f"Spend_Lag_{lag}d"] = float(history[-lag]) if len(history) >= lag else 0.0
    for w in (7, 30, 90):
        win = np.asarray(history[-w:] if history else [0.0], dtype=float)
        row[f"Rolling_Mean_{w}d"] = float(np.mean(win))
        row[f"Rolling_Std_{w}d"] = float(np.std(win, ddof=1)) if len(win) > 1 else 0.0
        row[f"Rolling_Sum_{w}d"] = float(np.sum(win))
        row[f"Rolling_Max_{w}d"] = float(np.max(win))
        row[f"Rolling_Min_{w}d"] = float(np.min(win))
    return row


def predict_spend(model: Any, feat_cols: list[str] | None, df_f: pd.DataFrame, year: int, month: int) -> float | None:
    """Recursively forecast daily spend across all days of (year, month) and return the monthly total."""
    if model is None or not feat_cols or df_f is None or df_f.empty:
        return None
    try:
        df_sorted = df_f.sort_values("Date").reset_index(drop=True)
        first_date = pd.Timestamp(df_sorted["Date"].min())
        days_in_month = calendar.monthrange(year, month)[1]
        target_start = pd.Timestamp(year=year, month=month, day=1)
        target_end = pd.Timestamp(year=year, month=month, day=days_in_month)

        df_hist = df_sorted[df_sorted["Date"] < target_start]
        if df_hist.empty:
            df_hist = df_sorted.iloc[: min(30, len(df_sorted))]
            cur_date = target_start
        else:
            cur_date = pd.Timestamp(df_hist["Date"].max()) + pd.Timedelta(days=1)

        history = df_hist["Total_Spend"].astype(float).tolist()
        avail = [c for c in feat_cols]

        monthly_sum = 0.0
        while cur_date <= target_end:
            feat_row = _build_day_features(cur_date, first_date, history)
            X_day = pd.DataFrame([{c: feat_row.get(c, 0.0) for c in avail}])[avail]
            daily_pred = max(0.0, float(model.predict(X_day)[0]))
            history.append(daily_pred)
            if cur_date >= target_start:
                monthly_sum += daily_pred
            cur_date += pd.Timedelta(days=1)

        return round(monthly_sum, 2)
    except Exception:
        return None


def detect_anomalies(df_c: pd.DataFrame | None) -> dict[str, Any]:
    """Identify unusual procurement transactions using Isolation Forest + category Z-score."""
    if df_c is None or len(df_c) < 10:
        return {"count": 0, "pct": 0.0, "total_flagged_spend_fmt": "Rs 0", "top": []}

    work = df_c.copy()
    cat_stats = work.groupby("Category")["Total_Spend"].agg(["mean", "std"]).rename(
        columns={"mean": "_cmean", "std": "_cstd"}
    )
    work = work.join(cat_stats, on="Category")
    work["_cstd"] = work["_cstd"].replace(0, np.nan).fillna(work["Total_Spend"].std() or 1.0)
    work["z_score"] = (work["Total_Spend"] - work["_cmean"]) / work["_cstd"]

    feats = work[["Quantity", "Unit_Price", "Total_Spend", "z_score"]].fillna(0.0)
    scaled = StandardScaler().fit_transform(feats)
    iso = IsolationForest(contamination=0.04, random_state=42)
    preds = iso.fit_predict(scaled)
    scores = iso.decision_function(scaled)

    work["_anomaly"] = preds == -1
    work["_score"] = scores
    flagged = work[work["_anomaly"]].sort_values("_score", ascending=True)

    top_list = []
    for _, r in flagged.head(6).iterrows():
        z = float(r["z_score"])
        reason = (
            f"Spend {z:+.1f}σ vs {r['Category']} avg"
            if abs(z) >= 1.5
            else f"Unusual qty ({int(r['Quantity'])}) × price (Rs {float(r['Unit_Price']):,.0f})"
        )
        top_list.append({
            "id": str(r.get("TransactionID", "")),
            "date": r["Order_Date"].strftime("%Y-%m-%d") if hasattr(r["Order_Date"], "strftime") else str(r["Order_Date"])[:10],
            "item": str(r.get("ItemName", "")),
            "category": str(r.get("Category", "")),
            "supplier": str(r.get("Supplier", "")),
            "total_spend_fmt": fmt(float(r["Total_Spend"])),
            "z_score": round(z, 2),
            "reason": reason,
        })

    flagged_sum = float(flagged["Total_Spend"].sum()) if len(flagged) else 0.0
    return {
        "count": int(len(flagged)),
        "pct": round(len(flagged) / len(work) * 100.0, 1),
        "total_flagged_spend_fmt": fmt(flagged_sum),
        "top": top_list,
    }


def build_sys_prompt(
    df_c: pd.DataFrame | None,
    df_f: pd.DataFrame | None = None,
    model: Any = None,
    feat_cols: list[str] | None = None,
) -> str:
    if df_c is None or df_c.empty:
        return "You are ProcureAI, an expert procurement analyst. No procurement dataset is currently loaded."

    ts = float(df_c["Total_Spend"].sum())
    n = len(df_c)
    dr = f"{df_c['Order_Date'].min().date()} to {df_c['Order_Date'].max().date()}"

    yearly_str = ", ".join(
        f"{int(yr)}: {fmt(val)}"
        for yr, val in df_c.groupby(df_c["Order_Date"].dt.year)["Total_Spend"].sum().sort_index().items()
    )
    cat_str = ", ".join(
        f"{cat}: {fmt(val)} ({val / ts * 100:.1f}%)"
        for cat, val in df_c.groupby("Category")["Total_Spend"].sum().sort_values(ascending=False).items()
    )
    sup_str = ", ".join(
        f"{sup}: {fmt(val)}"
        for sup, val in df_c.groupby("Supplier")["Total_Spend"].sum().sort_values(ascending=False).head(5).items()
    )

    fc_str = "Unavailable"
    if model is not None and df_f is not None and not df_f.empty:
        next_dt = pd.Timestamp(df_f["Date"].max()) + pd.DateOffset(months=1)
        fc_val = predict_spend(model, feat_cols, df_f, int(next_dt.year), int(next_dt.month))
        if fc_val is not None:
            fc_str = f"{MONTH_NAMES[next_dt.month - 1]} {next_dt.year} = {fmt(fc_val)}"

    anom = detect_anomalies(df_c)
    anom_items = "; ".join(
        f"{a['id']} ({a['item']}, {a['supplier']}, {a['date']}, {a['total_spend_fmt']}, {a['reason']})"
        for a in anom["top"][:3]
    )

    return (
        "You are ProcureAI, an expert procurement analyst. Answer ONLY using the verified PostgreSQL metrics below; "
        "be concise, accurate, and use bullet points.\n"
        f"- Overall: Total Spend={fmt(ts)}, Orders={n:,}, Date Range={dr}\n"
        f"- Yearly Spend: {yearly_str}\n"
        f"- Categories: {cat_str}\n"
        f"- Top 5 Suppliers: {sup_str}\n"
        f"- Next-Month ML Forecast (LightGBM): {fc_str}\n"
        f"- Isolation Forest Anomalies: {anom['count']} flagged orders ({anom['pct']}%, total {anom['total_flagged_spend_fmt']}). "
        f"Top outliers: {anom_items or 'None'}"
    )


GROQ_MODELS = [
    "qwen/qwen3.8-27b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]


def call_groq(messages: list[dict[str, str]], sys_text: str) -> str:
    key = get_groq_key()
    if not key:
        return "Add GROQ_API_KEY to your .env file."
    from groq import Groq

    client = Groq(api_key=key)
    last_err: Exception | None = None
    for model_id in GROQ_MODELS:
        try:
            resp = client.chat.completions.create(
                model=model_id,
                messages=[{"role": "system", "content": sys_text}] + messages,
                temperature=0.7,
                max_tokens=1024,
            )
            content = (resp.choices[0].message.content or "").strip()
            if content:
                return content
        except Exception as exc:
            last_err = exc
            continue
    return f"Groq error: {last_err}" if last_err else "No response from Groq."


def df_to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    out = df.copy()
    for col in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = out[col].dt.strftime("%Y-%m-%d")
    out = out.replace({np.nan: None})
    return out.to_dict(orient="records")


async def index(request: Request) -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


async def api_overview(request: Request) -> JSONResponse:
    df_c = cache.get_cleaned()
    df_f = cache.get_forecast()
    groq_key = get_groq_key()
    next_year = int(pd.Timestamp.now().year + 1)

    years = [next_year]
    real_months = 0
    if df_f is not None and not df_f.empty:
        years = sorted({int(y) for y in df_f["Year"].unique().tolist()} | {next_year})
        real_months = int(df_f["Date"].dt.to_period("M").nunique())

    if df_c is not None and not df_c.empty:
        total_spend = float(df_c["Total_Spend"].sum())
        total_orders = int(len(df_c))
        date_range = f"{df_c['Order_Date'].min().date()} to {df_c['Order_Date'].max().date()}"
    else:
        total_spend = 0.0
        total_orders = 0
        date_range = "N/A"

    return JSONResponse({
        "has_data": df_c is not None and not df_c.empty,
        "has_forecast": df_f is not None and not df_f.empty,
        "has_model": MODEL_PATH.exists() and FEATURES_PATH.exists(),
        "groq_connected": bool(groq_key),
        "db_connected": cache.data_source == "PostgreSQL" or verify_connection(),
        "data_source": cache.data_source,
        "total_spend": total_spend,
        "total_spend_fmt": fmt(total_spend) if total_orders else "N/A",
        "total_orders": total_orders,
        "real_months": real_months,
        "date_range": date_range,
        "years": years,
        "default_year": years[-1],
        "months": MONTH_NAMES,
    })


async def api_dashboard(request: Request) -> JSONResponse:
    df_c = cache.get_cleaned()
    df_f = cache.get_forecast()
    model, feat_cols = cache.get_model()

    if df_c is None or df_c.empty:
        return JSONResponse({"has_data": False})

    default_year = int(pd.Timestamp.now().year + 1)
    try:
        sel_year = int(request.query_params.get("year", default_year))
    except ValueError:
        sel_year = default_year
    try:
        sel_month = max(1, min(12, int(request.query_params.get("month", 1))))
    except ValueError:
        sel_month = 1

    include_pred = request.query_params.get("predict", "0") == "1"

    total_spend = float(df_c["Total_Spend"].sum())
    monthly_grp = df_c.groupby(df_c["Order_Date"].dt.to_period("M"))["Total_Spend"].sum()
    avg_monthly = float(monthly_grp.mean()) if len(monthly_grp) else 0.0
    prev_monthly = float(monthly_grp.iloc[-2]) if len(monthly_grp) > 1 else avg_monthly
    pct_chg = ((avg_monthly - prev_monthly) / prev_monthly * 100.0) if prev_monthly else 0.0
    total_orders = int(len(df_c))
    real_months = int(monthly_grp.shape[0])

    spend_trend = None
    if df_f is not None and not df_f.empty:
        monthly = df_f.groupby(df_f["Date"].dt.to_period("M"))["Total_Spend"].sum().reset_index()
        monthly["Date"] = monthly["Date"].dt.to_timestamp()
        last_real = df_c["Order_Date"].max()
        monthly["is_real"] = monthly["Date"] <= last_real
        real_df = monthly[monthly["is_real"]]
        train_idx = int(len(real_df) * 0.8)
        train_end = real_df.iloc[train_idx]["Date"] if len(real_df) > train_idx else last_real

        forecast_pt = None
        if include_pred and model is not None:
            pred = predict_spend(model, feat_cols, df_f, sel_year, sel_month)
            if pred is not None:
                forecast_pt = {
                    "date": f"{sel_year:04d}-{sel_month:02d}-01",
                    "value": round(pred, 2),
                }

        spend_trend = {
            "points": [
                {
                    "date": row["Date"].strftime("%Y-%m-%d"),
                    "label": row["Date"].strftime("%b %Y"),
                    "value": round(float(row["Total_Spend"]), 2),
                    "is_real": bool(row["is_real"]),
                }
                for _, row in monthly.iterrows()
            ],
            "train_end": train_end.strftime("%Y-%m-%d"),
            "forecast_point": forecast_pt,
        }

    sup = (
        df_c.groupby("Supplier")["Total_Spend"]
        .sum()
        .sort_values(ascending=True)
        .tail(10)
        .reset_index()
    )
    cat = df_c.groupby("Category")["Total_Spend"].sum().sort_values(ascending=False).reset_index()
    yr = df_c.groupby(df_c["Order_Date"].dt.year)["Total_Spend"].sum().reset_index()
    yr.columns = ["Year", "Total_Spend"]

    forecast_card = None
    if model is not None and df_f is not None and not df_f.empty:
        pred_val = predict_spend(model, feat_cols, df_f, sel_year, sel_month)
        hist_avg = avg_monthly
        last_month = float(monthly_grp.iloc[-1]) if len(monthly_grp) else 0.0
        rolling_3m = float(monthly_grp.iloc[-3:].mean()) if len(monthly_grp) >= 3 else avg_monthly
        quarter = (sel_month - 1) // 3 + 1
        diff_pct = ((pred_val - hist_avg) / hist_avg * 100.0) if pred_val is not None and hist_avg else 0.0
        forecast_card = {
            "year": sel_year,
            "month": sel_month,
            "month_name": MONTH_NAMES[sel_month - 1],
            "quarter": quarter,
            "pred_val": pred_val,
            "pred_fmt": fmt(pred_val),
            "pred_exact": f"Rs {pred_val:,.0f}" if pred_val is not None else "N/A",
            "hist_avg": hist_avg,
            "hist_avg_fmt": fmt(hist_avg),
            "diff_pct": round(diff_pct, 1),
            "rolling_3m": rolling_3m,
            "rolling_3m_fmt": fmt(rolling_3m),
            "last_month": last_month,
            "last_month_fmt": fmt(last_month),
        }

    return JSONResponse({
        "has_data": True,
        "kpis": {
            "total_spend": total_spend,
            "total_spend_fmt": fmt(total_spend),
            "avg_monthly": avg_monthly,
            "avg_monthly_fmt": fmt(avg_monthly),
            "pct_chg": round(pct_chg, 1),
            "total_orders": total_orders,
            "real_months": real_months,
        },
        "spend_trend": spend_trend,
        "top_suppliers": [
            {"supplier": str(r["Supplier"]), "total_spend": round(float(r["Total_Spend"]), 2)}
            for _, r in sup.iterrows()
        ],
        "categories": [
            {"category": str(r["Category"]), "total_spend": round(float(r["Total_Spend"]), 2)}
            for _, r in cat.iterrows()
        ],
        "yearly": [
            {"year": int(r["Year"]), "total_spend": round(float(r["Total_Spend"]), 2)}
            for _, r in yr.iterrows()
        ],
        "forecast": forecast_card,
        "anomalies": detect_anomalies(df_c),
    })


def filter_transactions(df_c: pd.DataFrame | None, category: str, supplier: str) -> pd.DataFrame:
    """Query filtered transactions directly from PostgreSQL, falling back to DataFrame."""
    try:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if category and category != "All":
            clauses.append('"Category" = :cat')
            params["cat"] = category
        if supplier and supplier != "All":
            clauses.append('"Supplier" = :sup')
            params["sup"] = supplier

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = text(f'SELECT * FROM {TABLE_CLEANED} {where_sql} ORDER BY "Order_Date" DESC')
        df = pd.read_sql(sql, _get_engine(), params=params)
        df["Order_Date"] = pd.to_datetime(df["Order_Date"])
        return df
    except Exception:
        if df_c is None:
            return pd.DataFrame()
        view = df_c
        if category and category != "All":
            view = view[view["Category"] == category]
        if supplier and supplier != "All":
            view = view[view["Supplier"] == supplier]
        return view.sort_values("Order_Date", ascending=False)


async def api_transactions(request: Request) -> JSONResponse:
    df_c = cache.get_cleaned()
    if df_c is None or df_c.empty:
        return JSONResponse({"has_data": False})

    category = request.query_params.get("category", "All")
    supplier = request.query_params.get("supplier", "All")
    cats = ["All"] + sorted(df_c["Category"].dropna().unique().tolist())
    sups = ["All"] + sorted(df_c["Supplier"].dropna().unique().tolist())

    view = filter_transactions(df_c, category, supplier)
    total = float(view["Total_Spend"].sum()) if len(view) else 0.0
    avg = float(view["Total_Spend"].mean()) if len(view) else 0.0

    return JSONResponse({
        "has_data": True,
        "categories": cats,
        "suppliers": sups,
        "summary": {
            "rows": int(len(view)),
            "total_spend_fmt": fmt(total),
            "avg_order_fmt": fmt(avg) if len(view) else "Rs 0",
        },
        "columns": list(view.columns),
        "records": df_to_records(view),
    })


async def api_transactions_download(request: Request) -> Response:
    df_c = cache.get_cleaned()
    if df_c is None or df_c.empty:
        return JSONResponse({"error": "No data available"}, status_code=404)
    category = request.query_params.get("category", "All")
    supplier = request.query_params.get("supplier", "All")
    view = filter_transactions(df_c, category, supplier)
    csv_bytes = view.to_csv(index=False).encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="procurement_filtered.csv"'},
    )


async def api_forecast_data(request: Request) -> JSONResponse:
    df_f = cache.get_forecast()
    if df_f is None or df_f.empty:
        return JSONResponse({"has_data": False})
    return JSONResponse({
        "has_data": True,
        "rows_count": int(len(df_f)),
        "cols_count": int(len(df_f.columns)),
        "columns": list(df_f.columns),
        "records": df_to_records(df_f),
    })


async def api_forecast_download(request: Request) -> Response:
    df_f = cache.get_forecast()
    if df_f is None or df_f.empty:
        return JSONResponse({"error": "No forecast data available"}, status_code=404)
    csv_bytes = df_f.to_csv(index=False).encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="forecast_ready.csv"'},
    )


async def api_model(request: Request) -> JSONResponse:
    model, feat_cols = cache.get_model()
    comparison = []
    best = None
    if COMPARISON_PATH.exists():
        comp = pd.read_csv(COMPARISON_PATH).sort_values("MAE")
        comparison = [
            {
                "model": str(r["Model"]),
                "mae": float(r["MAE"]),
                "rmse": float(r["RMSE"]) if "RMSE" in comp.columns and pd.notna(r["RMSE"]) else None,
                "r2": float(r["R2"]) if "R2" in comp.columns and pd.notna(r["R2"]) else None,
            }
            for _, r in comp.iterrows()
        ]
        if comparison:
            best = comparison[0]

    feature_importance = []
    if model is not None and feat_cols:
        try:
            if hasattr(model, "feature_importances_"):
                vals = model.feature_importances_
            elif hasattr(model, "named_steps") and "ridge" in model.named_steps:
                vals = np.abs(model.named_steps["ridge"].coef_)
            else:
                vals = []
            if len(vals) == len(feat_cols):
                imp = pd.DataFrame({"Feature": feat_cols, "Importance": vals})
                imp = imp.sort_values("Importance", ascending=True).tail(20)
                feature_importance = [
                    {"feature": str(r["Feature"]), "importance": float(r["Importance"])}
                    for _, r in imp.iterrows()
                ]
        except Exception:
            feature_importance = []

    return JSONResponse({
        "has_comparison": bool(comparison),
        "comparison": comparison,
        "best": best,
        "has_model": model is not None,
        "feature_importance": feature_importance,
    })


async def api_chat(request: Request) -> JSONResponse:
    body = await request.json()
    messages = body.get("messages", [])
    clean_msgs = [
        {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
        for m in messages
        if m.get("content")
    ]
    if not clean_msgs:
        return JSONResponse({"error": "No messages provided"}, status_code=400)
    df_c = cache.get_cleaned()
    df_f = cache.get_forecast()
    model, feat_cols = cache.get_model()
    reply = call_groq(clean_msgs, build_sys_prompt(df_c, df_f, model, feat_cols))
    return JSONResponse({"reply": reply})


routes = [
    Route("/", index, methods=["GET"]),
    Route("/api/overview", api_overview, methods=["GET"]),
    Route("/api/dashboard", api_dashboard, methods=["GET"]),
    Route("/api/data/transactions", api_transactions, methods=["GET"]),
    Route("/api/data/transactions/download", api_transactions_download, methods=["GET"]),
    Route("/api/data/forecast", api_forecast_data, methods=["GET"]),
    Route("/api/data/forecast/download", api_forecast_download, methods=["GET"]),
    Route("/api/model", api_model, methods=["GET"]),
    Route("/api/chat", api_chat, methods=["POST"]),
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

app = Starlette(debug=False, routes=routes)


if __name__ == "__main__":
    print("ProcureAI running at http://localhost:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000)
