"""Формулы расчёта размера позиции."""
from config import Config


def fixed_risk_size(balance: float, stop_loss_pct: float) -> float:
    """
    Базовая формула:
    risk_amount = balance × 2%
    position_size = risk_amount / |entry - stop_loss|_pct
    """
    risk_amount = balance * Config.RISK_PER_TRADE_PCT
    if stop_loss_pct <= 0:
        stop_loss_pct = Config.STOP_LOSS_DEFAULT_PCT
    position_size = risk_amount / stop_loss_pct
    max_size = balance * Config.MAX_POSITION_PCT
    return min(position_size, max_size)


def kelly_size(
    balance: float,
    win_prob: float,
    win_multiplier: float,
    kelly_fraction: float = Config.KELLY_FRACTION,
) -> float:
    """Quarter-Kelly position size."""
    if win_prob <= 0 or win_multiplier <= 0:
        return 0.0
    loss_prob = 1 - win_prob
    kelly_full = (win_prob * win_multiplier - loss_prob) / win_multiplier
    kelly_full = max(0, kelly_full)
    size = balance * kelly_full * kelly_fraction
    max_size = balance * Config.MAX_POSITION_PCT
    return min(size, max_size)


def blend_sizes(fixed: float, kelly: float, alpha: float = 0.5) -> float:
    """Взвешенная комбинация fixed-risk и Kelly."""
    return alpha * fixed + (1 - alpha) * kelly
