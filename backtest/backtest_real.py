"""
Бэктест на реальных исторических данных Bybit.

Требует: BYBIT_API_KEY в .env (read-only ключ достаточен).

Запуск:
  python backtest/backtest_real.py
  python backtest/backtest_real.py --strategy trend --symbol BTC/USDT --limit 2000

Отличие от run_backtest.py:
  - Берёт максимально доступные данные (limit до 5000 свечей)
  - Прогоняет все три стратегии последовательно
  - Сохраняет сводный отчёт в backtest/results/real_data_report.json
  - Выводит сравнительную таблицу стратегий
"""
import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from loguru import logger

from config import Config


def _check_api_key():
    if not Config.BYBIT_API_KEY:
        print("\n" + "=" * 60)
        print("  BYBIT_API_KEY не задан")
        print("=" * 60)
        print("\nДля бэктеста на реальных данных нужен Bybit API key.")
        print("Получить бесплатно (read-only):")
        print("  1. bybit.com → Account → API Management")
        print("  2. Create New Key → Read-Only")
        print("  3. Добавить в .env:")
        print("       BYBIT_API_KEY=ваш_ключ")
        print("       BYBIT_API_SECRET=ваш_секрет")
        print("\nПока запускаем бэктест на mock-данных (GBM)...")
        print("=" * 60 + "\n")
        return False
    return True


async def run_real_backtest(
    symbol: str = "BTC/USDT",
    timeframe: str = "1h",
    limit: int = 2000,
    strategies: list[str] | None = None,
):
    from entropy.data.market import get_market_fetcher
    from entropy.execution.paper_trader import PaperTrader
    from entropy.monitoring.metrics import summary
    from entropy.risk.guard import RiskGuard
    from backtest.run_backtest import _run_on_df, _print_stats

    if strategies is None:
        strategies = ["trend", "reversion", "drawdown"]

    using_real = _check_api_key()

    fetcher = get_market_fetcher()
    logger.info(
        f"{'Реальные данные' if using_real else 'Mock данные'}: "
        f"{symbol} {timeframe} limit={limit}"
    )

    df_full = await fetcher.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    await fetcher.close()

    split = int(len(df_full) * 0.70)
    df_train = df_full.iloc[:split]
    df_test  = df_full.iloc[split:]

    logger.info(
        f"Данные: {len(df_full)} свечей | "
        f"Train: {len(df_train)} | Test: {len(df_test)}"
    )
    if len(df_full) > 0:
        first = df_full.index[0].strftime("%Y-%m-%d")
        last  = df_full.index[-1].strftime("%Y-%m-%d")
        logger.info(f"Период: {first} → {last}")

    all_results = {}
    print("\n" + "=" * 60)
    print(f"  Бэктест {'реальных' if using_real else 'mock'} данных: {symbol} {timeframe}")
    print(f"  {len(df_full)} свечей | train 70% / test 30%")
    print("=" * 60)

    for strategy in strategies:
        print(f"\n>>> Стратегия: {strategy.upper()}")
        results = {}
        for label, df in [("in_sample", df_train), ("out_of_sample", df_test)]:
            trader = PaperTrader(Config.INITIAL_BALANCE_USD)
            guard  = RiskGuard(Config.INITIAL_BALANCE_USD)
            equity = [Config.INITIAL_BALANCE_USD]
            _run_on_df(df, trader, guard, equity, strategy, commission=0.001)
            stats = summary(trader.closed_trades, equity)
            stats["n_bars"] = len(df)
            results[label] = stats
            _print_stats(label, stats)
        all_results[strategy] = results

    # Сводная таблица
    print("\n" + "=" * 60)
    print("  СВОДНАЯ ТАБЛИЦА (out-of-sample)")
    print("=" * 60)
    print(f"{'Стратегия':<12} {'Сделок':>8} {'WR':>8} {'Sharpe':>8} {'MaxDD':>8} {'P&L $':>10}")
    print("-" * 60)
    for strat, res in all_results.items():
        oos = res.get("out_of_sample", {})
        print(
            f"{strat:<12} "
            f"{oos.get('total_trades', 0):>8} "
            f"{oos.get('win_rate', 0):>8.1%} "
            f"{oos.get('sharpe', 0):>8.2f} "
            f"{oos.get('max_drawdown', 0):>8.1%} "
            f"{oos.get('total_pnl_usd', 0):>+10.2f}"
        )

    # Сохраняем отчёт
    output = {
        "symbol": symbol,
        "timeframe": timeframe,
        "n_candles": len(df_full),
        "data_source": "bybit" if using_real else "mock_gbm",
        "run_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "strategies": all_results,
    }
    out_dir = os.path.join(os.path.dirname(__file__), "results")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "real_data_report.json")
    with open(out_path, "w") as f:
        json.dump(output, f, indent=2)
    print(f"\nОтчёт сохранён: {out_path}")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Entropy Backtest на реальных данных")
    parser.add_argument("--symbol",    default="BTC/USDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--limit",     type=int, default=2000,
                        help="Количество свечей (max ~2000 для Bybit бесплатно)")
    parser.add_argument("--strategy",  default=None,
                        choices=["trend", "reversion", "drawdown"],
                        help="Одна стратегия (по умолчанию все три)")
    args = parser.parse_args()

    strategies = [args.strategy] if args.strategy else ["trend", "reversion", "drawdown"]
    asyncio.run(run_real_backtest(args.symbol, args.timeframe, args.limit, strategies))
