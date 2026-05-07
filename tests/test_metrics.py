"""Тесты: метрики производительности."""
import pytest

from entropy.monitoring.metrics import (
    sharpe_ratio, max_drawdown, win_rate, profit_factor, summary
)


def test_sharpe_positive_returns():
    returns = [0.01, 0.02, 0.015, 0.01, 0.02]
    assert sharpe_ratio(returns) > 0


def test_sharpe_mixed_returns():
    returns = [0.01, -0.02, 0.015, -0.01, 0.02]
    ratio = sharpe_ratio(returns)
    assert isinstance(ratio, float)


def test_max_drawdown_flat():
    curve = [1000, 1000, 1000]
    assert max_drawdown(curve) == pytest.approx(0.0)


def test_max_drawdown_declining():
    curve = [1000, 900, 800, 850]
    dd = max_drawdown(curve)
    assert dd == pytest.approx(0.20, rel=0.01)


def test_win_rate(sample_trades):
    wr = win_rate(sample_trades)
    assert wr == pytest.approx(0.6, rel=0.01)


def test_profit_factor(sample_trades):
    pf = profit_factor(sample_trades)
    assert pf > 1.0


def test_summary_keys(sample_trades):
    result = summary(sample_trades, [1000, 1100, 1050, 1200])
    for key in ("total_trades", "win_rate", "sharpe", "max_drawdown", "total_pnl_usd"):
        assert key in result
