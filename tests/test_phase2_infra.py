"""Тесты: execution (Kalshi paper, crypto slippage), telegram formatters,
health endpoint, DeFi yield manager (без web3)."""
import asyncio

import pytest

from entropy.execution.paper_trader import PaperTrader
from entropy.monitoring.telegram_bot import (
    fmt_close_alert,
    fmt_config,
    fmt_positions,
    fmt_status,
    fmt_trade_alert,
    fmt_circuit_breaker_alert,
)
from entropy.defi.yield_manager import DeFiYieldManager
from entropy.monitoring import health


# ── Kalshi client (paper mode) ────────────────────────────────────────────────

class TestKalshiClientPaperMode:
    """Тестируем только бумажный режим — реальный API не нужен."""

    def test_generate_order_id_unique(self):
        from entropy.execution.kalshi import _generate_order_id
        ids = {_generate_order_id() for _ in range(100)}
        assert len(ids) == 100

    @pytest.mark.asyncio
    async def test_place_order_paper_mode(self):
        from entropy.execution.kalshi import KalshiClient
        from config import Config
        # Config.MODE уже "paper"
        assert Config.is_paper()
        client = KalshiClient()
        result = await client.place_order(
            ticker="FED-JUN26",
            side="yes",
            action="buy",
            count=10,
            price_cents=45,
        )
        assert result["status"] == "paper"
        assert result["ticker"] == "FED-JUN26"
        assert result["count"] == 10
        assert result["price_cents"] == 45

    @pytest.mark.asyncio
    async def test_place_order_returns_side_and_action(self):
        from entropy.execution.kalshi import KalshiClient
        client = KalshiClient()
        result = await client.place_order("TICK", "no", "sell", 5, 55)
        assert result["side"] == "no"
        assert result["action"] == "sell"


# ── CryptoExchange (paper mode + slippage) ────────────────────────────────────

class TestCryptoExchangePaperMode:
    @pytest.mark.asyncio
    async def test_place_limit_order_paper(self):
        from entropy.execution.crypto import CryptoExchange
        ex = CryptoExchange("bybit")
        result = await ex.place_limit_order("BTC/USDT", "buy", 0.001, 50_000)
        assert result["status"] == "paper"
        assert result["symbol"] == "BTC/USDT"
        assert result["side"] == "buy"

    @pytest.mark.asyncio
    async def test_place_market_order_paper(self):
        from entropy.execution.crypto import CryptoExchange
        ex = CryptoExchange("bybit")
        result = await ex.place_market_order("ETH/USDT", "sell", 0.1)
        assert result["status"] == "paper"

    def test_unsupported_exchange_raises(self):
        from entropy.execution.crypto import CryptoExchange
        with pytest.raises(ValueError, match="не поддерживается"):
            CryptoExchange("kraken")

    def test_supported_exchanges(self):
        from entropy.execution.crypto import CryptoExchange
        for ex_id in ("bybit", "mexc", "binance"):
            ex = CryptoExchange(ex_id)
            assert ex._exchange_id == ex_id


# ── Telegram formatters ───────────────────────────────────────────────────────

class TestTelegramFormatters:
    def test_fmt_trade_alert_contains_key_fields(self):
        decision = {
            "action": "BUY", "direction": "LONG",
            "our_probability": 0.72, "confidence": 0.78,
            "kl_divergence": 0.083, "edge_score": 8.3, "edge": 0.14,
        }
        market = {
            "symbol": "BTC/USDT", "description": "BTC/USDT",
            "platform": "Polymarket", "market_price": 0.58, "regime": "BULL",
        }
        text = fmt_trade_alert(decision, market, 174)
        assert "ENTROPY" in text
        assert "BTC/USDT" in text
        assert "72%" in text
        assert "58%" in text
        assert "$174" in text
        assert "BULL" in text

    def test_fmt_close_alert_profit(self):
        trade = {"pnl_usd": 50.0, "pnl_pct": 0.05, "symbol": "BTC/USDT", "reason": "take_profit"}
        text = fmt_close_alert(trade)
        assert "✅" in text
        assert "+50.00" in text
        assert "take_profit" in text

    def test_fmt_close_alert_loss(self):
        trade = {"pnl_usd": -30.0, "pnl_pct": -0.03, "symbol": "ETH/USDT", "reason": "stop_loss"}
        text = fmt_close_alert(trade)
        assert "❌" in text
        assert "-30.00" in text

    def test_fmt_status_running(self):
        positions = [{"symbol": "BTC/USDT", "side": "LONG", "size_usd": 200, "entry_price": 50000}]
        text = fmt_status(2050.0, positions, "BULL", 3600, halted=False)
        assert "РАБОТАЕТ" in text
        assert "2050.00" in text
        assert "BULL" in text
        assert "1.0ч" in text

    def test_fmt_status_halted(self):
        text = fmt_status(1800.0, [], "BEAR", 7200, halted=True)
        assert "ОСТАНОВЛЕН" in text

    def test_fmt_positions_empty(self):
        text = fmt_positions([], {})
        assert "нет" in text.lower()

    def test_fmt_positions_with_profit(self):
        positions = [{"symbol": "BTC/USDT", "side": "LONG", "size_usd": 200, "entry_price": 50_000}]
        text = fmt_positions(positions, {"BTC/USDT": 55_000})
        assert "BTC/USDT" in text
        assert "📈" in text
        assert "+10.00%" in text

    def test_fmt_positions_short_with_loss(self):
        positions = [{"symbol": "ETH/USDT", "side": "SHORT", "size_usd": 100, "entry_price": 3_000}]
        text = fmt_positions(positions, {"ETH/USDT": 3_300})
        assert "📉" in text

    def test_fmt_config_contains_all_sections(self):
        text = fmt_config()
        assert "Режим" in text
        assert "Kelly" in text
        assert "Min edge" in text
        assert "drawdown" in text.lower()
        assert "Модель" in text

    def test_fmt_circuit_breaker_contains_balance(self):
        text = fmt_circuit_breaker_alert("Max drawdown 16%", 1680.0)
        assert "CIRCUIT BREAKER" in text
        assert "1680.00" in text
        assert "/resume" in text


# ── Health endpoint ───────────────────────────────────────────────────────────

class TestHealthEndpoint:
    def test_init_sets_started_at(self):
        health.init()
        assert health._started_at is not None

    def test_uptime_increases(self):
        import time
        health.init()
        t1 = health._uptime_sec()
        time.sleep(0.05)
        t2 = health._uptime_sec()
        assert t2 > t1

    def test_init_with_state_callback(self):
        def cb():
            return {"balance": 2000, "mode": "paper"}
        health.init(get_state_callback=cb)
        assert health._get_state_cb is cb

    def test_uptime_non_negative(self):
        health.init()
        assert health._uptime_sec() >= 0


# ── DeFiYieldManager (без web3) ───────────────────────────────────────────────

class TestDeFiYieldManagerNoWeb3:
    def setup_method(self):
        self.m = DeFiYieldManager()

    @pytest.mark.asyncio
    async def test_should_deposit_disabled(self):
        """При DEFI_ENABLED=False всегда False."""
        from config import Config
        assert not Config.DEFI_ENABLED
        result = await self.m.should_deposit(500)
        assert result is False

    @pytest.mark.asyncio
    async def test_should_deposit_below_threshold(self):
        result = await self.m.should_deposit(50)  # < MIN_IDLE_USDC_FOR_DEFI=100
        assert result is False

    def test_to_state_dict(self):
        self.m._deposited_usdc = 250.0
        d = self.m.to_state_dict()
        assert d == {"aave_deposited_usdc": 250.0}

    def test_from_state_dict(self):
        self.m.from_state_dict({"aave_deposited_usdc": 375.5})
        assert self.m._deposited_usdc == 375.5

    def test_from_state_dict_missing_key(self):
        self.m.from_state_dict({})
        assert self.m._deposited_usdc == 0.0

    def test_state_roundtrip(self):
        self.m._deposited_usdc = 123.45
        state = self.m.to_state_dict()
        m2 = DeFiYieldManager()
        m2.from_state_dict(state)
        assert m2._deposited_usdc == pytest.approx(123.45)

    def test_ensure_web3_raises_without_key(self):
        from config import Config
        assert not Config.DEFI_ENABLED
        with pytest.raises(RuntimeError, match="DEFI_ENABLED"):
            self.m._ensure_web3()

    @pytest.mark.asyncio
    async def test_check_apy_alert_disabled_returns_none(self):
        """При отключённом DeFi APY check должен вернуть None без ошибки."""
        result = await self.m.check_apy_alert()
        assert result is None


# ── Strategy registry (Config) ────────────────────────────────────────────────

class TestStrategyRegistry:
    def test_phase1_strategies_enabled_by_default(self):
        from config import Config
        assert Config.STRATEGY_TREND_FOLLOWING is True
        assert Config.STRATEGY_MEAN_REVERSION is True
        assert Config.STRATEGY_NEWS_EVENT is True

    def test_phase2_strategies_disabled_by_default(self):
        from config import Config
        assert Config.STRATEGY_LATENCY_ARB is False
        assert Config.STRATEGY_DRAWDOWN_ACCUM is False

    def test_phase3_strategies_disabled_by_default(self):
        from config import Config
        assert Config.STRATEGY_CROSS_PLATFORM_ARB is False
        assert Config.STRATEGY_COPY_TRADING is False
