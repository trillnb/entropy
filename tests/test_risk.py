"""Тесты: RiskGuard, position sizing, circuit breaker."""
import pytest

from entropy.risk.guard import RiskGuard
from entropy.risk.position_sizing import fixed_risk_size, kelly_size


class TestFixedRiskSize:
    def test_basic(self):
        # risk_amount=200, size=200/0.05=4000, capped at 10%=1000
        size = fixed_risk_size(10_000, stop_loss_pct=0.05)
        assert size == pytest.approx(1000, rel=0.01)

    def test_cap_at_max_position(self):
        # При очень маленьком стопе размер ограничивается 10% баланса
        size = fixed_risk_size(10_000, stop_loss_pct=0.001)
        assert size <= 10_000 * 0.10 + 0.01

    def test_zero_stop_uses_default(self):
        size = fixed_risk_size(1_000, stop_loss_pct=0)
        assert size > 0


class TestKellySize:
    def test_positive_edge(self):
        size = kelly_size(10_000, win_prob=0.6, win_multiplier=2.0)
        assert size > 0
        assert size <= 10_000 * 0.10

    def test_no_edge_zero_size(self):
        size = kelly_size(10_000, win_prob=0.33, win_multiplier=2.0)
        assert size == 0.0

    def test_invalid_inputs(self):
        assert kelly_size(10_000, win_prob=0, win_multiplier=2) == 0.0
        assert kelly_size(10_000, win_prob=0.6, win_multiplier=0) == 0.0


class TestRiskGuard:
    def test_can_trade_initially(self):
        guard = RiskGuard(10_000)
        can, reason = guard.can_trade()
        assert can
        assert reason == ""

    def test_circuit_breaker_on_drawdown(self):
        guard = RiskGuard(10_000)
        guard.update_balance(10_000)
        triggered = guard.check_drawdown(8_400)  # -16% > -15% порог
        assert triggered
        can, _ = guard.can_trade()
        assert not can

    def test_no_circuit_on_small_drawdown(self):
        guard = RiskGuard(10_000)
        triggered = guard.check_drawdown(9_500)  # -5%
        assert not triggered

    def test_resume_clears_halt(self):
        guard = RiskGuard(10_000)
        guard.update_balance(10_000)
        guard.check_drawdown(8_000)
        assert not guard.can_trade()[0]
        guard.resume()
        assert guard.can_trade()[0]

    def test_max_positions_limit(self):
        guard = RiskGuard(10_000)
        guard.position_open()
        guard.position_open()
        guard.position_open()
        can, reason = guard.can_trade()
        assert not can
        assert "Max positions" in reason

    def test_position_size_calculated(self):
        guard = RiskGuard(10_000)
        decision = {"sl_pct": 0.05, "tp_pct": 0.15, "confidence": 0.7, "our_probability": 0.6}
        size = guard.calculate_position_size(10_000, decision)
        assert 0 < size <= 10_000 * 0.10

    def test_serialization_roundtrip(self):
        guard = RiskGuard(5_000)
        guard.update_balance(5_500)
        guard.position_open()
        d = guard.to_dict()
        guard2 = RiskGuard.from_dict(d, 5_000)
        assert guard2.state.peak_balance == guard.state.peak_balance
        assert guard2.state.open_positions_count == 1
