"""Фикстуры для тестов."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def sample_ohlcv() -> pd.DataFrame:
    np.random.seed(0)
    n = 250
    dates = pd.date_range(end="2026-05-08", periods=n, freq="h")
    price = 50_000 + np.cumsum(np.random.randn(n) * 300)
    df = pd.DataFrame({
        "open":   price * (1 + np.random.randn(n) * 0.001),
        "high":   price * (1 + abs(np.random.randn(n)) * 0.005),
        "low":    price * (1 - abs(np.random.randn(n)) * 0.005),
        "close":  price,
        "volume": np.random.uniform(100, 1000, n),
        "rsi":    np.clip(50 + np.random.randn(n) * 15, 0, 100),
        "macd_diff": np.random.randn(n) * 50,
        "bb_upper": price * 1.02,
        "bb_lower": price * 0.98,
        "bb_mid":   price,
        "ema50":  price * 0.99,
        "ema200": price * 0.98,
        "atr":    np.abs(np.random.randn(n) * 200),
        "volume_sma": np.random.uniform(100, 1000, n),
    }, index=dates)
    return df


@pytest.fixture
def sample_trades() -> list[dict]:
    return [
        {"pnl_usd":  50.0, "pnl_pct":  0.05, "closed_at": "2026-05-01T10:00:00"},
        {"pnl_usd": -30.0, "pnl_pct": -0.03, "closed_at": "2026-05-02T11:00:00"},
        {"pnl_usd":  80.0, "pnl_pct":  0.08, "closed_at": "2026-05-03T12:00:00"},
        {"pnl_usd": -10.0, "pnl_pct": -0.01, "closed_at": "2026-05-04T13:00:00"},
        {"pnl_usd": 120.0, "pnl_pct":  0.12, "closed_at": "2026-05-05T14:00:00"},
    ]
