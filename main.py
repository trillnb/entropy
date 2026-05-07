"""Entropy — точка входа. Главный цикл."""
import asyncio
import os
import signal
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI
from loguru import logger
import uvicorn

from config import Config
from entropy.data.market import get_market_fetcher
from entropy.data.news import get_news
from entropy.data.sentiment import fetch_fear_and_greed, interpret_fear_greed
from entropy.brain.pipeline import run_decision_pipeline
from entropy.execution.paper_trader import PaperTrader
from entropy.execution.state import load_state, save_state
from entropy.monitoring.telegram_bot import (
    send_message,
    send_trade_alert,
    send_circuit_breaker_alert,
    TelegramCommandListener,
)
from entropy.monitoring.reporter import send_daily_report
from entropy.risk.guard import RiskGuard

# ── Логирование ────────────────────────────────────────────────────────────────
os.makedirs("logs", exist_ok=True)
logger.add(
    "logs/entropy_{time:YYYY-MM-DD}.log",
    rotation="00:00",
    retention="30 days",
    serialize=True,
    level="DEBUG",
)

SYMBOLS = ["BTC/USDT", "ETH/USDT"]  # расширится в Phase 1

_shutdown = asyncio.Event()


# ── Health endpoint ─────────────────────────────────────────────────────────────
_start_time = datetime.utcnow()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    uptime = int((datetime.utcnow() - _start_time).total_seconds())
    return {"status": "ok", "mode": Config.MODE, "uptime": uptime}


# ── Основной цикл ───────────────────────────────────────────────────────────────
async def trading_cycle(
    fetcher,
    trader: PaperTrader,
    guard: RiskGuard,
    cmd_listener: TelegramCommandListener,
):
    logger.info(f"=== Цикл {datetime.utcnow().isoformat()} ===")

    # 1. Проверка circuit breaker
    can, reason = guard.can_trade()
    if not can:
        logger.warning(f"Торговля пропущена: {reason}")
        return

    # 2. Данные
    try:
        news = await get_news()
        sentiment = await fetch_fear_and_greed()
    except Exception as e:
        logger.error(f"Ошибка получения данных: {e}")
        news, sentiment = [], {"value": 50, "classification": "Neutral"}

    # 3. По каждому символу
    for symbol in SYMBOLS:
        try:
            df = await fetcher.fetch_ohlcv(symbol, timeframe=Config.MAIN_TIMEFRAME)
            ob = await fetcher.fetch_order_book(symbol)
            last_price = float(df["close"].iloc[-1])

            market_data = {
                "symbol": symbol,
                "description": symbol,
                "platform": "crypto",
                "ohlcv": df,
                "order_book": ob,
                "market_price": ob["bid"],
                "market_price_raw": str(last_price),
                "bayesian_prob": 0.5,  # заменится Stochastic Engine в Phase 1
                "regime": "UNKNOWN",   # заменится MarkovRegimeDetector
            }

            # 4. Решение
            decision = await run_decision_pipeline(market_data, news, sentiment)
            logger.info(
                f"{symbol}: action={decision['action']} "
                f"confidence={decision.get('confidence', 0):.2f}"
            )

            # 5. Исполнение
            if decision["action"] in ("BUY", "SELL"):
                current_val = trader.portfolio_value()
                guard.update_balance(current_val)

                # circuit breaker check
                if guard.check_drawdown(current_val):
                    await send_circuit_breaker_alert(
                        guard.state.halt_reason, current_val
                    )
                    return

                size = guard.calculate_position_size(current_val, decision)
                if size > 0:
                    sl_price = last_price * (1 - decision.get("sl_pct", Config.STOP_LOSS_DEFAULT_PCT))
                    tp_price = last_price * (1 + decision.get("tp_pct", Config.TAKE_PROFIT_DEFAULT_PCT))
                    side = "LONG" if decision["action"] == "BUY" else "SHORT"
                    trader.buy(symbol, size, last_price, sl_price, tp_price, side)
                    guard.position_open()
                    await send_trade_alert(decision, market_data, size)

            # 6. Проверяем стопы
            prices = {symbol: last_price}
            for pos_id, pos in list(trader.positions.items()):
                if pos.symbol == symbol:
                    if pos.stop_loss and last_price <= pos.stop_loss:
                        trade = trader.close(pos_id, last_price, "stop_loss")
                        guard.position_close()
                        from entropy.monitoring.telegram_bot import send_close_alert
                        await send_close_alert(trade)
                    elif pos.take_profit and last_price >= pos.take_profit:
                        trade = trader.close(pos_id, last_price, "take_profit")
                        guard.position_close()
                        from entropy.monitoring.telegram_bot import send_close_alert
                        await send_close_alert(trade)

        except Exception as e:
            logger.error(f"Ошибка цикла для {symbol}: {e}")
            await send_message(f"⚠️ Ошибка цикла {symbol}: {e}")

    # 7. Сохраняем состояние
    state = {
        "positions": trader.to_dict(),
        "risk_guard": guard.to_dict(),
        "defi": {"aave_deposited_usdc": 0},
    }
    save_state(state)

    # 8. Дневной отчёт в 21:00
    if datetime.utcnow().hour == 21:
        await send_daily_report(
            balance=trader.portfolio_value(),
            trades=trader.closed_trades,
            equity_curve=[Config.INITIAL_BALANCE_USD, trader.portfolio_value()],
        )

    # 9. Telegram команды
    await cmd_listener.poll()


async def run():
    logger.info(f"Entropy стартует. Режим: {Config.MODE.upper()}")

    missing = Config.validate()
    if missing:
        logger.warning(f"Отсутствуют ключи: {missing} — работаем в mock-режиме")

    # Загружаем состояние
    state = load_state()
    trader_data = state.get("positions", {})
    guard_data = state.get("risk_guard", {})

    trader = PaperTrader.from_dict(trader_data, Config.INITIAL_BALANCE_USD)
    guard = RiskGuard.from_dict(guard_data, Config.INITIAL_BALANCE_USD)
    fetcher = get_market_fetcher()

    def resume_trading():
        guard.resume()

    cmd_listener = TelegramCommandListener(resume_callback=resume_trading)

    await send_message(
        f"🚀 <b>Entropy запущен</b>\n"
        f"Режим: {Config.MODE.upper()}\n"
        f"Баланс: ${trader.balance:.2f}"
    )

    interval = Config.CYCLE_INTERVAL_MINUTES * 60

    try:
        while not _shutdown.is_set():
            await trading_cycle(fetcher, trader, guard, cmd_listener)
            logger.info(f"Следующий цикл через {Config.CYCLE_INTERVAL_MINUTES} мин")
            try:
                await asyncio.wait_for(_shutdown.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
    finally:
        await fetcher.close()
        logger.info("Entropy остановлен")


async def main():
    def _stop(*_):
        _shutdown.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _stop)

    server = uvicorn.Server(
        uvicorn.Config(app, host="0.0.0.0", port=Config.HEALTH_PORT, log_level="warning")
    )
    await asyncio.gather(run(), server.serve())


if __name__ == "__main__":
    asyncio.run(main())
