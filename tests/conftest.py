"""Фикстуры для тестов.

Используем GBM (геометрическое броуновское движение) вместо random walk:
  - BTC: sigma=60% annual → ~0.64% hourly, лёгкий uptrend drift
  - Realistic OHLCV: high/low строятся корректно (не могут быть хуже close)
  - seed=0 для воспроизводимости
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
import pandas as pd
import pytest


def _make_gbm_ohlcv(
    n: int = 250,
    start_price: float = 50_000.0,
    annual_vol: float = 0.60,
    annual_drift: float = 0.10,
    seed: int = 0,
) -> pd.DataFrame:
    """
    Генерирует реалистичный OHLCV DataFrame через GBM.

    sigma_h = annual_vol / sqrt(8760)  ≈ 0.64% per hour
    Это соответствует реальной волатильности BTC.
    """
    rng = np.random.default_rng(seed)
    dates = pd.date_range(end="2026-05-08", periods=n, freq="h")

    sigma_h = annual_vol / (8760 ** 0.5)
    mu_h    = annual_drift / 8760

    # GBM: S(t) = S(0) * cumprod(exp(mu - 0.5*sigma^2 + sigma*Z))
    returns = np.exp(
        (mu_h - 0.5 * sigma_h ** 2) + sigma_h * rng.standard_normal(n)
    )
    close = start_price * np.cumprod(returns)

    # OHLCV с реалистичными внутрибарными движениями
    intra_vol = sigma_h * 0.5
    open_  = close * np.exp(rng.standard_normal(n) * intra_vol * 0.3)
    high   = np.maximum(open_, close) * np.exp(np.abs(rng.standard_normal(n)) * intra_vol)
    low    = np.minimum(open_, close) * np.exp(-np.abs(rng.standard_normal(n)) * intra_vol)
    volume = rng.uniform(200, 800, n)

    df = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=dates,
    )

    # Технические индикаторы (упрощённые для скорости тестов)
    roll20 = pd.Series(close).rolling(20)
    std20  = roll20.std().fillna(close.std())
    mean20 = roll20.mean().fillna(close.mean())

    df["rsi"]       = _fast_rsi(close, 14)
    df["macd_diff"] = _fast_ema(close, 12) - _fast_ema(close, 26)
    df["bb_upper"]  = mean20 + 2 * std20
    df["bb_lower"]  = mean20 - 2 * std20
    df["bb_mid"]    = mean20
    df["ema50"]     = _fast_ema(close, 50)
    df["ema200"]    = _fast_ema(close, 200)
    df["atr"]       = (high - low) * 0.5
    df["volume_sma"] = pd.Series(volume).rolling(20).mean().fillna(volume.mean()).values

    return df


def _fast_ema(prices: np.ndarray, span: int) -> np.ndarray:
    """EMA без зависимости от ta — для скорости в тестах."""
    alpha = 2.0 / (span + 1)
    result = np.empty(len(prices))
    result[0] = prices[0]
    for i in range(1, len(prices)):
        result[i] = alpha * prices[i] + (1 - alpha) * result[i - 1]
    return result


def _fast_rsi(prices: np.ndarray, period: int = 14) -> np.ndarray:
    """RSI без зависимости от ta."""
    deltas = np.diff(prices, prepend=prices[0])
    gains  = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    avg_gain = np.zeros(len(prices))
    avg_loss = np.zeros(len(prices))
    avg_gain[period] = gains[1:period + 1].mean()
    avg_loss[period] = losses[1:period + 1].mean()

    for i in range(period + 1, len(prices)):
        avg_gain[i] = (avg_gain[i - 1] * (period - 1) + gains[i]) / period
        avg_loss[i] = (avg_loss[i - 1] * (period - 1) + losses[i]) / period

    with np.errstate(divide="ignore", invalid="ignore"):
        rs = np.where(avg_loss == 0, np.inf, avg_gain / avg_loss)
    rsi = np.where(rs == np.inf, 100.0, 100 - 100 / (1 + rs))
    rsi[:period] = 50.0  # прогрев
    return rsi


# ── Публичные фикстуры ────────────────────────────────────────────────────────

@pytest.fixture
def sample_ohlcv() -> pd.DataFrame:
    """
    250 свечей BTC/USDT с реалистичными GBM данными.
    Включает все технические индикаторы.
    """
    return _make_gbm_ohlcv(n=250, seed=0)


@pytest.fixture
def sample_ohlcv_bear() -> pd.DataFrame:
    """Медвежий рынок: отрицательный drift, высокая волатильность."""
    return _make_gbm_ohlcv(n=250, annual_drift=-0.30, annual_vol=0.80, seed=1)


@pytest.fixture
def sample_ohlcv_long() -> pd.DataFrame:
    """1000 свечей — для бэктеста и walk-forward."""
    return _make_gbm_ohlcv(n=1000, seed=42)


@pytest.fixture
def sample_trades() -> list[dict]:
    return [
        {"pnl_usd":  50.0, "pnl_pct":  0.05, "closed_at": "2026-05-01T10:00:00"},
        {"pnl_usd": -30.0, "pnl_pct": -0.03, "closed_at": "2026-05-02T11:00:00"},
        {"pnl_usd":  80.0, "pnl_pct":  0.08, "closed_at": "2026-05-03T12:00:00"},
        {"pnl_usd": -10.0, "pnl_pct": -0.01, "closed_at": "2026-05-04T13:00:00"},
        {"pnl_usd": 120.0, "pnl_pct":  0.12, "closed_at": "2026-05-05T14:00:00"},
    ]
