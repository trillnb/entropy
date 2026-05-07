"""Тесты: PaperTrader — buy/sell/portfolio_value."""
import pytest

from entropy.execution.paper_trader import PaperTrader


class TestPaperTrader:
    def test_buy_reduces_balance(self):
        trader = PaperTrader(10_000)
        trader.buy("BTC/USDT", 500, price=50_000, side="LONG")
        assert trader.balance == pytest.approx(9_500)

    def test_close_long_profit(self):
        trader = PaperTrader(10_000)
        pid = trader.buy("BTC/USDT", 1_000, price=50_000, side="LONG")
        trade = trader.close(pid, exit_price=55_000, reason="take_profit")
        assert trade["pnl_usd"] == pytest.approx(100, rel=0.01)  # +10%
        assert trader.balance == pytest.approx(10_100, rel=0.01)

    def test_close_long_loss(self):
        trader = PaperTrader(10_000)
        pid = trader.buy("BTC/USDT", 1_000, price=50_000, side="LONG")
        trade = trader.close(pid, exit_price=47_500, reason="stop_loss")
        assert trade["pnl_usd"] == pytest.approx(-50, rel=0.01)  # -5%

    def test_close_short_profit(self):
        trader = PaperTrader(10_000)
        pid = trader.buy("BTC/USDT", 1_000, price=50_000, side="SHORT")
        trade = trader.close(pid, exit_price=47_500, reason="take_profit")
        assert trade["pnl_usd"] > 0

    def test_portfolio_value_with_open_position(self):
        trader = PaperTrader(10_000)
        trader.buy("BTC/USDT", 1_000, price=50_000, side="LONG")
        val = trader.portfolio_value({"BTC/USDT": 52_500})
        assert val == pytest.approx(10_050, rel=0.01)

    def test_stop_loss_auto_close(self):
        trader = PaperTrader(10_000)
        pid = trader.buy("BTC/USDT", 1_000, price=50_000, stop_loss_price=47_500, side="LONG")
        trader.check_stops({"BTC/USDT": 47_000})
        assert pid not in trader.positions
        assert len(trader.closed_trades) == 1
        assert trader.closed_trades[0]["reason"] == "stop_loss"

    def test_take_profit_auto_close(self):
        trader = PaperTrader(10_000)
        pid = trader.buy("BTC/USDT", 1_000, price=50_000, take_profit_price=57_500, side="LONG")
        trader.check_stops({"BTC/USDT": 58_000})
        assert pid not in trader.positions
        assert trader.closed_trades[0]["reason"] == "take_profit"

    def test_insufficient_balance_capped(self):
        trader = PaperTrader(100)
        trader.buy("BTC/USDT", 500, price=50_000, side="LONG")
        assert trader.balance == pytest.approx(0, abs=1)

    def test_serialization_roundtrip(self):
        trader = PaperTrader(10_000)
        trader.buy("BTC/USDT", 500, price=50_000, side="LONG")
        d = trader.to_dict()
        trader2 = PaperTrader.from_dict(d, 10_000)
        assert trader2.balance == trader.balance
        assert len(trader2.positions) == len(trader.positions)
