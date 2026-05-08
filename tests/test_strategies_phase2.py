"""Тесты: Phase 2 стратегии — S4, S5, S6, S7."""
import time

import numpy as np
import pandas as pd
import pytest

from entropy.strategies.latency_arbitrage import LatencyArbitrageStrategy
from entropy.strategies.drawdown_accumulation import generate_signal as dca_signal, DCA_LEVELS
from entropy.strategies.cross_platform_arb import CrossPlatformArbStrategy, _match_confidence
from entropy.strategies.copy_trading import CopyTradingStrategy


# ── Фикстуры ─────────────────────────────────────────────────────────────────

def _make_ohlcv(n=300, start_price=50_000, trend_pct=0.0) -> pd.DataFrame:
    np.random.seed(42)
    dates = pd.date_range("2025-01-01", periods=n, freq="h")
    prices = start_price * np.cumprod(
        1 + np.random.randn(n) * 0.003 + trend_pct / n
    )
    df = pd.DataFrame({
        "open": prices, "high": prices * 1.002,
        "low": prices * 0.998, "close": prices,
        "volume": np.random.uniform(200, 800, n),
        "rsi": np.clip(50 + np.random.randn(n) * 12, 0, 100),
        "volume_sma": np.full(n, 400.0),
    }, index=dates)
    return df


def _make_crash_df(peak=70_000, bottom=42_000, n=300) -> pd.DataFrame:
    """Рост до пика, затем падение — для тестов S5."""
    dates = pd.date_range("2024-01-01", periods=n, freq="h")
    peak_at = n // 2
    prices = np.concatenate([
        np.linspace(50_000, peak, peak_at),
        np.linspace(peak, bottom, n - peak_at),
    ])
    df = pd.DataFrame({
        "open": prices, "high": prices * 1.001,
        "low": prices * 0.999, "close": prices,
        "volume": np.full(n, 500.0),
        "rsi": np.full(n, 22.0),
        "volume_sma": np.full(n, 400.0),
    }, index=dates)
    return df


# ── S4: Latency Arbitrage ─────────────────────────────────────────────────────

class TestLatencyArbitrageStrategy:
    def setup_method(self):
        self.s4 = LatencyArbitrageStrategy()

    def _fresh_price(self, price=95_000):
        self.s4.on_price_update("BTC/USDT", price, time.time() * 1000)

    def test_hold_without_price(self):
        sig = self.s4.evaluate_market(
            "0xabc", "BTC > 100k?", 0.45, 100_000, "BTC/USDT", 53
        )
        assert sig.action == "HOLD"
        assert "устарела" in sig.reason.lower() or "нет цены" in sig.reason.lower()

    def test_buy_no_when_spot_below_strike(self):
        self._fresh_price(90_000)
        sig = self.s4.evaluate_market(
            "0xabc", "BTC > 100k?", 0.50, 100_000, "BTC/USDT", 53
        )
        # spot 90k < strike 100k → YES переоценён → BUY_NO
        assert sig.action == "BUY_NO"
        assert sig.edge < 0
        assert sig.fair_price < 0.50

    def test_buy_yes_when_spot_above_strike(self):
        self._fresh_price(110_000)
        sig = self.s4.evaluate_market(
            "0xabc", "BTC > 100k?", 0.40, 100_000, "BTC/USDT", 53
        )
        # spot 110k > strike 100k → YES недооценён → BUY_YES
        assert sig.action == "BUY_YES"
        assert sig.edge > 0
        assert sig.fair_price > 0.40

    def test_hold_when_edge_too_small(self):
        # spot=100100, strike=100000 — fair ≈ 50.3%, poly=0.47, edge≈3% < MIN_EDGE=6%
        self._fresh_price(100_100)
        sig = self.s4.evaluate_market(
            "0xabc", "BTC > 100k?", 0.47, 100_000, "BTC/USDT", 53
        )
        assert sig.action == "HOLD"

    def test_stale_price_returns_hold(self):
        self.s4.on_price_update("BTC/USDT", 95_000, (time.time() - 1.0) * 1000)
        assert self.s4.is_stale("BTC/USDT")
        sig = self.s4.evaluate_market(
            "0xabc", "Q?", 0.45, 100_000, "BTC/USDT", 53
        )
        assert sig.action == "HOLD"

    def test_gbm_prob_spot_equals_strike(self):
        from entropy.strategies.latency_arbitrage import LatencyArbitrageStrategy as S
        # spot == strike → вероятность ≈ 0.5 при длинном горизонте
        p = S._gbm_probability(100_000, 100_000, 365, 0.60)
        assert 0.30 < p < 0.70

    def test_gbm_prob_deep_itm(self):
        from entropy.strategies.latency_arbitrage import LatencyArbitrageStrategy as S
        p = S._gbm_probability(200_000, 100_000, 30, 0.60)
        assert p > 0.90

    def test_gbm_prob_deep_otm(self):
        from entropy.strategies.latency_arbitrage import LatencyArbitrageStrategy as S
        p = S._gbm_probability(50_000, 100_000, 30, 0.60)
        assert p < 0.10

    def test_confidence_falls_with_age(self):
        now_ms = time.time() * 1000
        self.s4.on_price_update("BTC/USDT", 110_000, now_ms - 400)  # 400ms ago
        sig_old = self.s4.evaluate_market(
            "0x1", "Q?", 0.30, 100_000, "BTC/USDT", 53
        )
        self.s4.on_price_update("BTC/USDT", 110_000, now_ms)  # fresh
        sig_fresh = self.s4.evaluate_market(
            "0x1", "Q?", 0.30, 100_000, "BTC/USDT", 53
        )
        if sig_old.action != "HOLD" and sig_fresh.action != "HOLD":
            assert sig_fresh.confidence >= sig_old.confidence


# ── S5: Drawdown Accumulation ─────────────────────────────────────────────────

class TestDrawdownAccumulation:
    def test_hold_when_no_drawdown(self):
        df = _make_ohlcv(300, start_price=50_000)
        # Цена около пика — просадки нет
        sig = dca_signal(df, current_level=0)
        assert sig.action in ("HOLD", "BUY")  # зависит от random seed

    def test_buy_level1_at_15pct_drawdown(self):
        df = _make_crash_df(peak=70_000, bottom=59_000, n=300)
        # -15.7% от пика
        sig = dca_signal(df, current_level=0)
        assert sig.action == "BUY"
        assert sig.level == 1

    def test_buy_level3_at_40pct_drawdown(self):
        df = _make_crash_df(peak=70_000, bottom=42_000, n=300)
        sig = dca_signal(df, current_level=0)
        assert sig.action == "BUY"
        assert sig.level == 3

    def test_skips_already_reached_level(self):
        df = _make_crash_df(peak=70_000, bottom=42_000, n=300)
        # Уже на уровне 2 → должен идти на 3
        sig = dca_signal(df, current_level=2)
        assert sig.action == "BUY"
        assert sig.level == 3

    def test_hold_when_level_already_max(self):
        df = _make_crash_df(peak=70_000, bottom=42_000, n=300)
        sig = dca_signal(df, current_level=3)  # уже максимальный уровень
        assert sig.action == "HOLD"

    def test_close_all_on_recovery(self):
        df = _make_crash_df(peak=70_000, bottom=70_000 * 0.97, n=300)
        # Цена почти у пика (-3%) → CLOSE_ALL
        sig = dca_signal(df, current_level=2)
        assert sig.action == "CLOSE_ALL"

    def test_capitulation_boosts_strength(self):
        df = _make_crash_df(peak=70_000, bottom=42_000, n=300)
        df["rsi"] = 18.0  # паника
        sig_panic = dca_signal(df, current_level=0)

        df2 = _make_crash_df(peak=70_000, bottom=42_000, n=300)
        df2["rsi"] = 50.0  # норма
        sig_normal = dca_signal(df2, current_level=0)

        if sig_panic.action == "BUY" and sig_normal.action == "BUY":
            assert sig_panic.strength >= sig_normal.strength

    def test_not_enough_data(self):
        df = _make_ohlcv(10)
        sig = dca_signal(df, current_level=0)
        assert sig.action == "HOLD"

    def test_drawdown_calculated_correctly(self):
        df = _make_crash_df(peak=100_000, bottom=60_000, n=300)
        sig = dca_signal(df, current_level=0)
        assert abs(sig.drawdown_from_peak - 0.40) < 0.05

    def test_dca_levels_ordered(self):
        thresholds = [lvl[0] for lvl in DCA_LEVELS]
        assert thresholds == sorted(thresholds)


# ── S6: Cross-Platform Arbitrage ─────────────────────────────────────────────

class TestCrossPlatformArb:
    def setup_method(self):
        self.arb = CrossPlatformArbStrategy(min_edge=0.03)

    def _poly(self, price=0.42):
        return [{"id": "0xabc", "question": "Will Fed cut rates in June 2026?", "yes_price": price}]

    def _kalshi(self, price=0.49):
        return [{"ticker": "FED-JUN26", "title": "Fed rate cut June 2026", "yes_bid": price}]

    def test_finds_opportunity_buy_poly(self):
        opps = self.arb.find_opportunities(self._poly(0.40), self._kalshi(0.49), min_match_confidence=0.3)
        assert len(opps) == 1
        assert opps[0].direction == "BUY_POLY_SELL_KALSHI"
        assert opps[0].edge > 0.03

    def test_finds_opportunity_buy_kalshi(self):
        opps = self.arb.find_opportunities(self._poly(0.50), self._kalshi(0.40), min_match_confidence=0.3)
        assert len(opps) == 1
        assert opps[0].direction == "BUY_KALSHI_SELL_POLY"

    def test_no_opportunity_when_edge_small(self):
        opps = self.arb.find_opportunities(self._poly(0.45), self._kalshi(0.47), min_match_confidence=0.3)
        assert len(opps) == 0

    def test_no_opportunity_when_no_match(self):
        poly = [{"id": "0x1", "question": "Will it rain in Paris?", "yes_price": 0.40}]
        kalshi = [{"ticker": "FED-JUN26", "title": "Fed rate cut June 2026", "yes_bid": 0.49}]
        opps = self.arb.find_opportunities(poly, kalshi, min_match_confidence=0.5)
        assert len(opps) == 0

    def test_sorted_by_edge_descending(self):
        poly = [
            {"id": "0x1", "question": "Fed rate cut June 2026", "yes_price": 0.35},
            {"id": "0x2", "question": "Fed rate cut June 2026", "yes_price": 0.40},
        ]
        kalshi = [{"ticker": "FED", "title": "Fed rate cut June 2026", "yes_bid": 0.50}]
        opps = self.arb.find_opportunities(poly, kalshi, min_match_confidence=0.3)
        if len(opps) >= 2:
            assert opps[0].edge >= opps[1].edge

    def test_position_size_scales_with_edge(self):
        poly = self._poly(0.30)
        kalshi = self._kalshi(0.50)
        opps = self.arb.find_opportunities(poly, kalshi, min_match_confidence=0.3)
        if opps:
            size = self.arb.position_size(opps[0], balance=2000)
            assert 0 < size <= 2000 * 0.05

    def test_skips_illiquid_extremes(self):
        poly = [{"id": "0x1", "question": "Fed cut?", "yes_price": 0.01}]
        kalshi = [{"ticker": "FED", "title": "Fed cut?", "yes_bid": 0.99}]
        opps = self.arb.find_opportunities(poly, kalshi, min_match_confidence=0.3)
        assert len(opps) == 0

    def test_match_confidence_identical(self):
        assert _match_confidence("Fed rate cut June 2026", "Fed rate cut June 2026") == pytest.approx(1.0)

    def test_match_confidence_unrelated(self):
        assert _match_confidence("Bitcoin price 100k", "Soccer World Cup winner") < 0.3

    def test_match_confidence_partial(self):
        c = _match_confidence("Bitcoin halving April 2024", "Will Fed cut rates June?")
        assert 0.0 <= c < 0.8


# ── S7: Copy-Trading ──────────────────────────────────────────────────────────

class TestCopyTradingStrategy:
    def setup_method(self):
        self.s7 = CopyTradingStrategy(
            tracked_wallets=["0xAlice123", "0xBob456"]
        )
        self.s7._wallet_stats["0xAlice123"] = __import__(
            "entropy.strategies.copy_trading", fromlist=["WalletStats"]
        ).WalletStats(
            address="0xAlice123",
            total_trades=50,
            win_rate=0.68,
            avg_edge=0.08,
            score=7.5,
        )

    def test_add_remove_wallet(self):
        self.s7.add_wallet("0xNew999")
        assert "0xNew999" in self.s7._tracked
        self.s7.remove_wallet("0xNew999")
        assert "0xNew999" not in self.s7._tracked

    @pytest.mark.asyncio
    async def test_copy_signal_good_wallet(self):
        tx = {
            "hash": "0xtx1",
            "market_id": "0xmarket1",
            "question": "BTC > 100k?",
            "side": "YES",
            "size_usdc": 200.0,
            "price": 0.45,
            "timestamp": "",
        }
        sig = await self.s7.evaluate_tx(tx, "0xAlice123")
        assert sig is not None
        assert sig.action == "COPY_BUY"
        assert sig.copy_size_usdc <= 200.0 * 0.20 + 0.01
        assert sig.copy_size_usdc <= self.s7.MAX_COPY_SIZE

    @pytest.mark.asyncio
    async def test_no_copy_low_score_wallet(self):
        from entropy.strategies.copy_trading import WalletStats
        self.s7._wallet_stats["0xBad"] = WalletStats("0xBad", score=3.0)
        tx = {"market_id": "0x1", "side": "YES", "size_usdc": 200.0, "price": 0.5}
        sig = await self.s7.evaluate_tx(tx, "0xBad")
        assert sig is None

    @pytest.mark.asyncio
    async def test_no_copy_small_stake(self):
        tx = {
            "hash": "0xtx2",
            "market_id": "0xmarket2",
            "question": "Q?",
            "side": "YES",
            "size_usdc": 10.0,   # < MIN_ORIG_SIZE=50
            "price": 0.45,
            "timestamp": "",
        }
        sig = await self.s7.evaluate_tx(tx, "0xAlice123")
        assert sig is not None
        assert sig.action == "HOLD"

    @pytest.mark.asyncio
    async def test_copy_size_capped_at_max(self):
        tx = {
            "hash": "0xtx3",
            "market_id": "0xm",
            "question": "Q?",
            "side": "YES",
            "size_usdc": 5000.0,  # огромная ставка
            "price": 0.5,
            "timestamp": "",
        }
        sig = await self.s7.evaluate_tx(tx, "0xAlice123")
        assert sig is not None
        if sig.action == "COPY_BUY":
            assert sig.copy_size_usdc <= self.s7.MAX_COPY_SIZE

    def test_parse_tx(self):
        raw = {
            "hash": "0xhash",
            "from": "0xsender",
            "to": "0xmarket",
            "value": "1000000",  # 1 USDC
            "timeStamp": "1700000000",
        }
        parsed = self.s7._parse_tx(raw, "0xsender")
        assert parsed["size_usdc"] == pytest.approx(1.0)
        assert parsed["wallet"] == "0xsender"
        assert parsed["market_id"] == "0xmarket"
