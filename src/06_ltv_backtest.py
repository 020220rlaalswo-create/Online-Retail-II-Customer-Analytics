"""06. Out-of-time evaluation of heuristic 12-month revenue estimates.

Train: purchases strictly before 2010-12-01.
Test:  2010-12-01 (inclusive) through 2011-12-01 (exclusive).
Only customers observed in training are scored; new test-period customers are excluded.
This evaluates a fixed 12-month horizon without using future transactions as features.
"""
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

BASE = Path(__file__).resolve().parents[1]
SOURCE = BASE / "data" / "processed" / "online_retail_cleaned.csv"
OUT = BASE / "data" / "processed"
CUTOFF = pd.Timestamp("2010-12-01")
END = CUTOFF + pd.DateOffset(months=12)
DECAY_DAYS = 180

df = pd.read_csv(SOURCE, parse_dates=["InvoiceDate"])
df["Revenue"] = df["Quantity"] * df["Price"]
train = df.loc[df["InvoiceDate"] < CUTOFF]
test = df.loc[(df["InvoiceDate"] >= CUTOFF) & (df["InvoiceDate"] < END)]
if train.empty or test.empty:
    raise ValueError("Insufficient observations for the specified backtest dates.")

features = train.groupby("Customer ID").agg(
    first_purchase=("InvoiceDate", "min"),
    last_purchase=("InvoiceDate", "max"),
    frequency=("Invoice", "nunique"),
    monetary=("Revenue", "sum"),
)
# Use elapsed time from first to last purchase, floored at one month,
# consistent with src/04_ltv.py; this can inflate single-purchase estimates.
features["observation_months"] = (
    (features["last_purchase"] - features["first_purchase"]).dt.days / 30
).clip(lower=1)
# Exposure through the prediction cutoff, rather than only between first and last
# purchases. This avoids treating dormant customers as if their entire
# historical spend occurred during a short, continuously active window.
features["tenure_months"] = (
    (CUTOFF - features["first_purchase"]).dt.total_seconds() / (30 * 86400)
).clip(lower=1)
features["recency_days"] = (CUTOFF - features["last_purchase"]).dt.days
features["baseline_12m"] = features["monetary"] / features["observation_months"] * 12
features["binary_12m"] = features["baseline_12m"] * (
    features["recency_days"] <= DECAY_DAYS
)
features["decay_12m"] = features["baseline_12m"] * np.exp(
    -features["recency_days"] / DECAY_DAYS
)
actual = test.groupby("Customer ID")["Revenue"].sum()
# Conservative alternative: annualize over the entire observed customer tenure
# up to the cutoff, then apply the same prespecified recency decay.
# No test-period information is used to construct either predictor.
features["tenure_decay_12m"] = (
    features["monetary"] / features["tenure_months"] * 12
    * np.exp(-features["recency_days"] / DECAY_DAYS)
)
features["actual_next_12m"] = actual.reindex(features.index, fill_value=0)
features.index.name = "Customer ID"

metrics = []
y = features["actual_next_12m"].to_numpy()
for name in ("baseline_12m", "binary_12m", "decay_12m", "tenure_decay_12m"):
    pred = features[name].to_numpy()
    mae = float(np.mean(np.abs(pred - y)))
    rmse = float(np.sqrt(np.mean((pred - y) ** 2)))
    # WAPE is sensitive to extreme spenders; use with MAE and rank correlation.
    wape = float(np.sum(np.abs(pred - y)) / np.sum(np.abs(y))) if np.sum(np.abs(y)) else np.nan
    rho = float(spearmanr(pred, y).statistic) if np.unique(pred).size > 1 and np.unique(y).size > 1 else np.nan
    metrics.append({
        "model": name,
        "train_end_exclusive": CUTOFF.date().isoformat(),
        "test_end_exclusive": END.date().isoformat(),
        "customers": len(features),
        "mae": mae,
        "rmse": rmse,
        "wape": wape,
        "spearman_rho": rho,
        "predicted_total": float(pred.sum()),
        "actual_total": float(y.sum()),
    })

features.reset_index().to_csv(OUT / "ltv_backtest_customers.csv", index=False)
pd.DataFrame(metrics).to_csv(OUT / "ltv_backtest_metrics.csv", index=False)
print(pd.DataFrame(metrics).round(3).to_string(index=False))
print("\nCaveats: gross positive sales only; no refunds, acquisition costs, or future new customers.")\nprint("The tenure-decay variant is experimental: evaluate its metrics before claiming improvement.")
