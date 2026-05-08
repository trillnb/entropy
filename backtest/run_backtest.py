"""
Бэктест стратегий на исторических данных.
Запуск: python backtest/run_backtest.py --strategy trend --symbol BTC/USDT
"""
import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pandas as pd
from loguru import logger

from config import Config
from entropy.data.market import get_market_fetcher
from entropy.execution.paper_trader import PaperTrader
from entropy.monitoring.metrics import summary
from entropy.risk.guard import RiskGuard
from entropy.stochastic.pipeline import stochastic_decision_pipeline
from entropy.strategies import trend_following, mean_reversion
from entropy.strategies.drawdown_accumulation import generate_signal as dca_signal


async def run_backtest(
    symbol: str = "BTC/USDT",
    strategy: str = "trend",
    timeframe: str = "1h",
    initial_balance: float = 2000.0,
    commission: float = 0.001,
) -> dict:
    logger.info(f"Бэктест: {strategy} {symbol} {timeframe} balance=${initial_balance}")

    fetcher = get_market_fetcher()
    df_full = await fetcher.fetch_ohlcv(symbol, timeframe=timeframe, limit=1000)
    await fetcher.close()

    if len(df_full) < 300:
        logger.warning(f"Мало данных для бэктеста: {len(df_full)} свечей")

    trader = PaperTrader(initial_balance)
    guard = RiskGuard(initial_balance)
    equity_curve = [initial_balance]
    open_pos: dict[str, dict] = {}  # pos_id → {decision_id, ...}

    # Используем первые 70% — in-sample, последние 30% — out-of-sample
    split = int(len(df_full) * 0.70)
    df_train = df_full.iloc[:split]
    df_test = df_full.iloc[split:]
    logger.info(f"Train: {len(df_train)} свечей, Test: {len(df_test)} свечей")

    results = {}
    for label, df in [("in_sample", df_train), ("out_of_sample", df_test)]:
        trader = PaperTrader(initial_balance)
        guard = RiskGuard(initial_balance)
        equity_curve = [initial_balance]
        _run_on_df(df, trader, guard, equity_curve, strategy, commission)
        stats = summary(trader.closed_trades, equity_curve)
        stats["n_bars"] = len(df)
        results[label] = stats
        _print_stats(label, stats)

    # Сохраняем результат
    output = {
        "strategy": strategy,
        "symbol": symbol,
        "timeframe": timeframe,
        "run_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        **results,
    }
    out_path = os.path.join(
        os.path.dirname(__file__), "results",
        f"{strategy}_{symbol.replace('/', '')}_{timeframe}.json",
    )
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(output, f, indent=2)
    logger.info(f"Результат сохранён: {out_path}")
    return output


def _run_on_df(
    df: pd.DataFrame,
    trader: PaperTrader,
    guard: RiskGuard,
    equity_curve: list,
    strategy: str,
    commission: float,
    count_from: int = 0,
):
    # Проходим по свечам с look-ahead защитой (используем только данные до текущей свечи)
    # count_from: сделки, открытые ДО этой свечи, не считаются (для walk-forward OOS-оценки)
    trades_before = len(trader.closed_trades)
    dca_level = 0  # текущий уровень DCA для стратегии S5

    for i in range(50 if strategy == "drawdown" else 210, len(df)):
        window = df.iloc[:i]
        last = window.iloc[-1]
        price = float(last["close"])

        # Проверяем стопы; синхронизируем счётчик открытых позиций в guard
        open_before = len(trader.positions)
        trader.check_stops({_extract_symbol(trader): price})
        closed_now = open_before - len(trader.positions)
        for _ in range(closed_now):
            guard.position_close()

        # Обновляем equity
        val = trader.portfolio_value({_extract_symbol(trader): price})
        equity_curve.append(val)
        guard.update_balance(val)

        if guard.check_drawdown(val):
            logger.warning(f"Circuit breaker на свече {i}")
            break

        # Генерируем сигнал
        if strategy == "trend":
            sig = trend_following.generate_signal(window)
        elif strategy == "reversion":
            sig = mean_reversion.generate_signal(window)
        elif strategy == "drawdown":
            sig = dca_signal(window, current_level=dca_level)
        else:
            continue

        if sig.action == "HOLD":
            continue

        # В режиме walk-forward не открываем позиции в прогревочном периоде
        if count_from and i < count_from:
            continue

        # S5: CLOSE_ALL — закрываем все позиции при восстановлении
        if strategy == "drawdown" and sig.action == "CLOSE_ALL":
            for pid in list(trader.positions.keys()):
                trader.close(pid, price, "dca_recovery")
                guard.position_close()
            dca_level = 0
            continue

        can, _ = guard.can_trade()
        if not can:
            continue

        size = guard.calculate_position_size(val, {
            "sl_pct": sig.stop_loss_pct,
            "tp_pct": sig.take_profit_pct,
            "confidence": sig.strength,
            "our_probability": 0.55 if sig.action == "BUY" else 0.45,
        })
        size *= (1 - commission)  # вычитаем комиссию

        if size < 5:
            continue

        sl_price = price * (1 - sig.stop_loss_pct) if sig.direction == "LONG" else price * (1 + sig.stop_loss_pct)
        tp_price = price * (1 + sig.take_profit_pct) if sig.direction == "LONG" else price * (1 - sig.take_profit_pct)

        pid = trader.buy("BT", size, price, sl_price, tp_price, sig.direction)
        guard.position_open()
        if strategy == "drawdown":
            dca_level = getattr(sig, "level", dca_level)

    # Закрываем все открытые позиции по последней цене
    last_price = float(df.iloc[-1]["close"])
    for pid in list(trader.positions.keys()):
        trader.close(pid, last_price, "backtest_end")
        guard.position_close()


def _extract_symbol(trader: PaperTrader) -> str:
    for pos in trader.positions.values():
        return pos.symbol
    return "BT"


def _print_stats(label: str, stats: dict):
    print(f"\n{'='*40}")
    print(f"  {label.upper()}")
    print(f"{'='*40}")
    print(f"  Сделок:       {stats['total_trades']}")
    print(f"  Win Rate:     {stats['win_rate']:.1%}")
    print(f"  Profit Factor:{stats['profit_factor']:.2f}")
    print(f"  Sharpe:       {stats['sharpe']:.2f}")
    print(f"  Max Drawdown: {stats['max_drawdown']:.1%}")
    print(f"  Total P&L:    ${stats['total_pnl_usd']:+.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Entropy Backtest")
    parser.add_argument("--strategy", default="trend", choices=["trend", "reversion", "drawdown"])
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--balance", type=float, default=2000)
    args = parser.parse_args()

    asyncio.run(run_backtest(args.symbol, args.strategy, args.timeframe, args.balance))
