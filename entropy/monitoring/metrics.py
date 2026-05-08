"""Метрики производительности: Sharpe, Sortino, Drawdown, Win Rate."""
import math
from typing import Optional

import numpy as np


def sharpe_ratio(returns: list[float], risk_free: float = 0.0, periods_per_year: int = 8760) -> float:
    """Sharpe ratio. periods_per_year=8760 для часовых свечей."""
    if len(returns) < 2:
        return 0.0
    arr = np.array(returns)
    excess = arr - risk_free / periods_per_year
    std = np.std(excess)
    if std == 0:
        return 0.0
    return float(np.mean(excess) / std * math.sqrt(periods_per_year))


def sortino_ratio(returns: list[float], risk_free: float = 0.0, periods_per_year: int = 8760) -> float:
    arr = np.array(returns)
    excess = arr - risk_free / periods_per_year
    downside = arr[arr < 0]
    if len(downside) == 0:
        return float("inf")
    downside_std = np.std(downside)
    if downside_std == 0:
        return 0.0
    return float(np.mean(excess) / downside_std * math.sqrt(periods_per_year))


def max_drawdown(equity_curve: list[float]) -> float:
    """Максимальная просадка от пика."""
    if len(equity_curve) < 2:
        return 0.0
    arr = np.array(equity_curve)
    peak = np.maximum.accumulate(arr)
    dd = (peak - arr) / peak
    return float(np.max(dd))


def calmar_ratio(annual_return: float, max_dd: float) -> float:
    if max_dd == 0:
        return float("inf")
    return annual_return / max_dd


def win_rate(trades: list[dict]) -> float:
    if not trades:
        return 0.0
    wins = sum(1 for t in trades if t.get("pnl_usd", 0) > 0)
    return wins / len(trades)


def profit_factor(trades: list[dict]) -> float:
    gross_profit = sum(t["pnl_usd"] for t in trades if t.get("pnl_usd", 0) > 0)
    gross_loss = abs(sum(t["pnl_usd"] for t in trades if t.get("pnl_usd", 0) < 0))
    if gross_loss == 0:
        return float("inf")
    return gross_profit / gross_loss


def summary(trades: list[dict], equity_curve: Optional[list[float]] = None) -> dict:
    # Sharpe считаем по equity curve (hourly returns), а не по сделкам
    if equity_curve and len(equity_curve) > 2:
        eq = np.array(equity_curve, dtype=float)
        returns = list(np.diff(eq) / eq[:-1])
    else:
        returns = [t.get("pnl_pct", 0) for t in trades]
    return {
        "total_trades": len(trades),
        "win_rate": win_rate(trades),
        "profit_factor": profit_factor(trades),
        "sharpe": sharpe_ratio(returns),
        "sortino": sortino_ratio(returns),
        "max_drawdown": max_drawdown(equity_curve or [1.0]),
        "total_pnl_usd": sum(t.get("pnl_usd", 0) for t in trades),
    }
