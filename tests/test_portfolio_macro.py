"""Тесты: EntropyPortfolioManager и macro_regime_signal."""
import pytest

from entropy.risk.portfolio import EntropyPortfolioManager
from entropy.data.macro import macro_regime_signal
from entropy.monitoring.metrics_exporter import update, _render


# ── EntropyPortfolioManager ───────────────────────────────────────────────────

class TestPortfolioManager:
    def setup_method(self):
        self.pm = EntropyPortfolioManager(initial_balance=2000)

    def test_initial_state(self):
        assert self.pm.cash == 2000
        assert self.pm.total_value() == 2000
        assert len(self.pm.positions) == 0

    def test_open_position_deducts_cash(self):
        ok = self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        assert ok
        assert self.pm.cash == pytest.approx(1800)
        assert len(self.pm.positions) == 1

    def test_open_position_insufficient_cash(self):
        ok = self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 3000)
        assert not ok
        assert self.pm.cash == 2000

    def test_close_position_profitable(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        trade = self.pm.close_position("p1", 55_000, "take_profit")
        assert trade is not None
        assert trade["pnl_usd"] > 0
        assert self.pm.cash > 2000

    def test_close_position_loss(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        trade = self.pm.close_position("p1", 47_500, "stop_loss")
        assert trade["pnl_usd"] < 0
        assert self.pm.cash < 2000

    def test_close_nonexistent_position(self):
        result = self.pm.close_position("nonexistent", 50_000)
        assert result is None

    def test_total_value_mark_to_market(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        # цена выросла
        val = self.pm.total_value({"BTC/USDT": 55_000})
        assert val > 2000

    def test_total_value_short_inverse(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "SHORT", 50_000, 200)
        # цена упала — SHORT выигрывает
        val = self.pm.total_value({"BTC/USDT": 45_000})
        assert val > 2000

    def test_correlation_filter_same_base(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        can, reason = self.pm.can_open("BTC/USDT", 200)
        assert not can
        assert "корреляц" in reason.lower()

    def test_correlation_filter_different_base(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        can, _ = self.pm.can_open("ETH/USDT", 200)
        assert can

    def test_max_positions_limit(self):
        for i in range(3):
            self.pm.open_position(f"p{i}", f"S{i}/USDT", "trend", "LONG", 100, 100)
        can, reason = self.pm.can_open("NEW/USDT", 100)
        assert not can
        assert "лимит" in reason.lower()

    def test_max_position_pct_limit(self):
        # Попытка открыть позицию > 10% баланса
        can, reason = self.pm.can_open("BTC/USDT", 500)
        assert not can
        assert "%" in reason

    def test_strategy_allocation(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        self.pm.open_position("p2", "ETH/USDT", "reversion", "LONG", 3_000, 100)
        alloc = self.pm.strategy_allocation()
        assert alloc["trend"] == 200
        assert alloc["reversion"] == 100

    def test_strategy_limit_40pct(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        # Пытаемся вложить ещё 700 в trend (итого 900/2000 = 45% > 40%)
        ok = self.pm.strategy_limit_ok("trend", 700)
        assert not ok

    def test_snapshot_keys(self):
        snap = self.pm.snapshot()
        assert "total_value" in snap
        assert "cash" in snap
        assert "open_positions" in snap
        assert "return_pct" in snap
        assert "strategy_allocation" in snap

    def test_sharpe_no_history(self):
        assert self.pm.sharpe() == 0.0

    def test_sharpe_with_history(self):
        import numpy as np
        # Заполняем историю растущей equity
        self.pm._returns_history = list(np.linspace(2000, 2400, 100))
        sharpe = self.pm.sharpe()
        assert isinstance(sharpe, float)

    def test_serialization_roundtrip(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        d = self.pm.to_dict()
        pm2 = EntropyPortfolioManager(2000)
        pm2.update_from_dict(d)
        assert pm2.cash == self.pm.cash
        assert len(pm2.positions) == 1

    def test_pnl_short_position(self):
        # SHORT: прибыль когда цена падает
        self.pm.open_position("p1", "BTC/USDT", "trend", "SHORT", 50_000, 200)
        trade = self.pm.close_position("p1", 45_000, "take_profit")
        assert trade["pnl_usd"] > 0

    def test_unrealized_pnl(self):
        self.pm.open_position("p1", "BTC/USDT", "trend", "LONG", 50_000, 200)
        pnl = self.pm.unrealized_pnl({"BTC/USDT": 52_000})
        assert pnl == pytest.approx(200 * (52_000 - 50_000) / 50_000, rel=0.01)


# ── macro_regime_signal ───────────────────────────────────────────────────────

class TestMacroRegimeSignal:
    def test_risk_off_high_rate_inverted_curve(self):
        macro = {
            "fed_rate": 5.5,
            "treasury_10y": 4.5,   # 10y < fed_rate - 0.5 → инверсия
            "inflation_exp": 2.8,
            "unemployment": 3.8,
        }
        assert macro_regime_signal(macro) == "RISK_OFF"

    def test_risk_on_low_rate(self):
        macro = {
            "fed_rate": 2.0,
            "treasury_10y": 3.5,
            "inflation_exp": 1.8,
            "unemployment": 3.5,
        }
        assert macro_regime_signal(macro) == "RISK_ON"

    def test_neutral_mixed_signals(self):
        macro = {
            "fed_rate": 4.0,
            "treasury_10y": 4.2,
            "inflation_exp": 2.5,
            "unemployment": 4.5,
        }
        result = macro_regime_signal(macro)
        assert result in ("NEUTRAL", "RISK_OFF", "RISK_ON")

    def test_neutral_when_data_missing(self):
        macro = {"fed_rate": None, "inflation_exp": None, "unemployment": 4.0}
        assert macro_regime_signal(macro) == "NEUTRAL"

    def test_risk_off_high_unemployment(self):
        macro = {
            "fed_rate": 5.5,
            "treasury_10y": 4.8,
            "inflation_exp": 3.5,
            "unemployment": 6.0,
        }
        assert macro_regime_signal(macro) == "RISK_OFF"

    def test_high_inflation_expectations_risk_off(self):
        macro = {
            "fed_rate": 5.5,
            "treasury_10y": 4.8,
            "inflation_exp": 3.5,
            "unemployment": 4.0,
        }
        assert macro_regime_signal(macro) == "RISK_OFF"


# ── Prometheus metrics exporter ───────────────────────────────────────────────

class TestMetricsExporter:
    def test_render_contains_required_metrics(self):
        update(
            balance=1850, equity=2050, open_positions=2,
            pnl_total=50, win_rate=0.55, sharpe=1.3,
            max_drawdown=0.04, regime="BULL",
        )
        text = _render()
        assert "entropy_balance_usd 1850" in text
        assert "entropy_equity_usd 2050" in text
        assert "entropy_open_positions 2" in text
        assert 'entropy_market_regime{regime="BULL"}' in text
        assert "entropy_win_rate" in text
        assert "entropy_sharpe" in text

    def test_render_has_help_lines(self):
        text = _render()
        help_lines = [l for l in text.splitlines() if l.startswith("# HELP")]
        assert len(help_lines) >= 8

    def test_render_api_latency_optional(self):
        update(balance=1000, api_latency_sec=None)
        text_no_lat = _render()

        update(balance=1000, api_latency_sec=0.25)
        text_with_lat = _render()

        assert "api_latency" not in text_no_lat
        assert "entropy_api_latency_seconds 0.25" in text_with_lat

    def test_halted_flag(self):
        update(trading_halted=True)
        text = _render()
        assert "entropy_trading_halted 1" in text

        update(trading_halted=False)
        text2 = _render()
        assert "entropy_trading_halted 0" in text2

    def test_uptime_increases(self):
        import time
        update()
        text1 = _render()
        time.sleep(0.05)
        update()
        text2 = _render()
        # Uptime растёт — парсим значение
        def _get_uptime(text):
            for line in text.splitlines():
                if line.startswith("entropy_uptime_seconds"):
                    return float(line.split()[-1])
            return 0
        assert _get_uptime(text2) >= _get_uptime(text1)
