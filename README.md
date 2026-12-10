# ProcureAI — Procurement Spend Intelligence Platform

A full-stack AI-powered procurement dashboard with LightGBM forecasting, Groq AI agent, and a Starlette + Uvicorn localhost web app.

---

## Project Structure

```
ProcureAI/
├── app.py               ← Localhost web server (Starlette + Uvicorn, run this)
├── static/              ← HTML/CSS/JS frontend
├── train_model.py       ← Train LightGBM + compare all models
├── main.py              ← ETL + feature engineering pipeline
├── database.py          ← PostgreSQL helpers
├── load_data.py         ← Raw CSV → PostgreSQL staging
├── validate_data.py     ← Date & data quality audit
├── config.py            ← All paths, constants, DB settings
├── requirements.txt     ← Python dependencies
├── .env                 ← Your Groq API key (never commit this)
├── .gitignore
│
├── DATA/                ← Put your CSV here
├── processed_data/      ← Auto-created after pipeline runs
├── models/              ← Saved LightGBM model
└── logs/
```

---

## Setup (Step by Step)

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Add your Groq API key
Open `.env` and replace the placeholder:
```
GROQ_API_KEY=gsk_your_actual_key_here
```
Get a free key at: https://console.groq.com

### 3. Set PostgreSQL password
Open `config.py`:
```python
DB_URL = "postgresql://postgres:YOUR_PASSWORD@localhost:5432/etl_db"
```

### 4. Put your CSV in the DATA/ folder
```
DATA/spend_analysis_dataset.csv
```

### 5. Run the ETL pipeline
```bash
python main.py
```

### 6. Train the model
```bash
python train_model.py
```

### 7. Launch the app
```bash
python app.py
```
Then open `http://localhost:8000` in your browser.

---

## Pages

| Page | What it does |
|---|---|
| 🏠 Welcome | Animated landing screen with summary KPIs |
| 📊 Dashboard | KPIs, spend trend, live LightGBM prediction, quick AI chat |
| 📁 Data | Browse and filter cleaned transactions + forecast dataset |
| 🤖 Model | MAE comparison chart + LightGBM feature importance |
| 💬 AI Agent | Full chatbot powered by Groq Llama3 |

---

## Models Trained

| Model | Notes |
|---|---|
| Naive | Baseline — last value repeated |
| Prophet | Facebook time-series model (optional) |
| SARIMAX | Statistical seasonal model (optional) |
| **LightGBM** | ✅ Best performer — used for live predictions |

---

## Security
- Groq API key is stored in `.env` — never committed to Git
- `.gitignore` excludes `.env`, models, and processed data
