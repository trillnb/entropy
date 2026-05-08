"""
Walk-Forward Validation: 5 фолдов.
Каждый фолд: оптимизация на train, тест на out-of-sample.
Цель: убедиться что стратегия работает не только на in-sample.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pandas as pd
from loguru import logger

from backtest.run_backtest import _run_on_df
from entropy.data.market import get_market_fetcher
from entropy.execution.paper_trader import PaperTrader
from entropy.monitoring.metrics import summary
from entropy.risk.guard import RiskGuard


async def walk_forward(
    symbol: str = "BTC/USDT",
    strategy: str = "trend",
    timeframe: str = "1h",
    n_folds: int = 5,
    initial_balance: float = 2000.0,
    train_pct: float = 0.70,
) -> dict:
    fetcher = get_market_fetcher()
    df = await fetcher.fetch_ohlcv(symbol, timeframe, limit=2000)
    await fetcher.close()

    fold_size = len(df) // n_folds
    results = []

    for i in range(n_folds):
        start = i * fold_size
        end = start + fold_size
        fold_df = df.iloc[start:end]

        split = int(len(fold_df) * train_pct)

        # Запускаем стратегию на всём фолде: первые split свечей — прогрев,
        # считаем только сделки, открытые после split (out-of-sample оценка)
        trader_test = PaperTrader(initial_balance)
        guard_test = RiskGuard(initial_balance)
        equity = [initial_balance]
        _run_on_df(fold_df, trader_test, guard_test, equity, strategy, commission=0.001,
                   count_from=split)

        oos_trades = trader_test.closed_trades  # все сделки открыты только в OOS
        stats = summary(oos_trades, equity)
        stats["fold"] = i + 1
        stats["bars"] = len(fold_df) - split
        results.append(stats)

        status = "✅" if stats["sharpe"] > 1.0 else "⚠️"
        logger.info(
            f"Fold {i+1}/{n_folds}: Sharpe={stats['sharpe']:.2f} "
            f"WR={stats['win_rate']:.1%} DD={stats['max_drawdown']:.1%} {status}"
        )

    positive_folds = sum(1 for r in results if r["total_pnl_usd"] > 0)
    avg_sharpe = sum(r["sharpe"] for r in results) / n_folds if results else 0

    output = {
        "strategy": strategy,
        "symbol": symbol,
        "n_folds": n_folds,
        "folds": results,
        "positive_folds": positive_folds,
        "avg_sharpe": round(avg_sharpe, 3),
        "pass": positive_folds >= (n_folds - 1),
    }
    print(f"\n{'='*40}")
    print(f"Walk-Forward: {positive_folds}/{n_folds} прибыльных фолдов")
    print(f"Средний Sharpe: {avg_sharpe:.2f}")
    print(f"Результат: {'✅ PASS' if output['pass'] else '❌ FAIL'}")

    out_path = os.path.join(
        os.path.dirname(__file__), "results",
        f"wf_{strategy}_{symbol.replace('/', '')}_{timeframe}.json",
    )
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(output, f, indent=2)
    return output


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--strategy", default="trend", choices=["trend", "reversion", "drawdown"])
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument("--folds", type=int, default=5)
    args = parser.parse_args()
    asyncio.run(walk_forward(args.symbol, args.strategy, n_folds=args.folds))
