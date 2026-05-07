"""Entropy — точка входа. Главный цикл (Phase 1)."""
import asyncio
import os
import signal
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from loguru import logger
import uvicorn

from config import Config
from entropy import db
from entropy.data.market import get_market_fetcher
from entropy.data.news import get_news
from entropy.data.sentiment import fetch_fear_and_greed
from entropy.brain.pipeline import run_decision_pipeline
from entropy.execution.paper_trader import PaperTrader
from entropy.execution.state import load_state, save_state
from entropy.monitoring.telegram_bot import (
    send_message,
    send_trade_alert,
    send_close_alert,
    send_circuit_breaker_alert,
    TelegramCommandListener,
)
from entropy.monitoring.reporter import send_daily_report, send_weekly_report
from entropy.risk.guard import RiskGuard
from entropy.stochastic.pipeline import stochastic_decision_pipeline
from entropy.strategies import trend_following, mean_reversion

# ── Логирование ────────────────────────────────────────────────────────────────
os.makedirs("logs", exist_ok=True)
logger.add(
    "logs/entropy_{time:YYYY-MM-DD}.log",
    rotation="00:00",
    retention="30 days",
    serialize=True,
    level="DEBUG",
)

SYMBOLS = ["BTC/USDT", "ETH/USDT"]

_shutdown = asyncio.Event()
_start_time = datetime.now(timezone.utc)


# ── Health endpoint ─────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    uptime = int((datetime.now(timezone.utc) - _start_time).total_seconds())
    return {"status": "ok", "mode": Config.MODE, "uptime": uptime}


# ── Основной цикл ───────────────────────────────────────────────────────────────
async def trading_cycle(
    fetcher,
    trader: PaperTrader,
    guard: RiskGuard,
    cmd_listener: TelegramCommandListener,
    news: list[dict],
    sentiment: dict,
):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    logger.info(f"=== Цикл {now.isoformat()} | Баланс: ${trader.portfolio_value():.2f} ===")

    can, reason = guard.can_trade()
    if not can:
        logger.warning(f"Торговля пропущена: {reason}")
        return

    # Snapshot в БД каждый цикл
    val = trader.portfolio_value()
    db.save_snapshot({
        "total_value": val,
        "cash_balance": trader.balance,
        "positions_value": val - trader.balance,
        "peak_value": guard.state.peak_balance,
        "drawdown_pct": (guard.state.peak_balance - val) / guard.state.peak_balance
        if guard.state.peak_balance > 0 else 0,
        "regime": "UNKNOWN",
    })

    for symbol in SYMBOLS:
        try:
            df = await fetcher.fetch_ohlcv(symbol, timeframe=Config.MAIN_TIMEFRAME)
            ob = await fetcher.fetch_order_book(symbol)
            last_price = float(df["close"].iloc[-1])

            # ── Stochastic Pipeline ──────────────────────────────────────────
            stoch = stochastic_decision_pipeline(
                df=df,
                news=news,
                market_price=last_price,
                balance=trader.portfolio_value(),
                prior_prob=0.5,
                is_prediction_market=False,
            )

            # ── Стратегия S1: Trend Following ────────────────────────────────
            trend_sig = trend_following.generate_signal(df)

            # Объединяем: stochastic должен пропустить, стратегия даёт направление
            if not stoch.should_trade or trend_sig.action == "HOLD":
                logger.info(
                    f"{symbol}: HOLD | stoch={stoch.should_trade} "
                    f"trend={trend_sig.action} | {stoch.hold_reason or trend_sig.reason}"
                )
                continue

            # Направления должны совпасть
            stoch_dir = stoch.direction  # BUY или SELL
            if stoch_dir != trend_sig.action:
                logger.info(f"{symbol}: stoch={stoch_dir} vs trend={trend_sig.action} — расхождение, HOLD")
                continue

            # ── Claude финальная проверка ────────────────────────────────────
            market_data = {
                "symbol": symbol,
                "description": symbol,
                "platform": "crypto",
                "ohlcv": df,
                "order_book": ob,
                "market_price": ob["bid"],
                "market_price_raw": str(last_price),
                "bayesian_prob": stoch.bayesian_prob,
                "regime": stoch.regime.value,
            }
            claude_decision = await run_decision_pipeline(
                market_data, news, sentiment,
                edge_analysis={
                    "kl_divergence": stoch.kl_divergence,
                    "score": stoch.edge_score,
                    "edge": stoch.edge,
                },
            )

            if claude_decision["action"] == "HOLD":
                logger.info(f"{symbol}: Claude HOLD — {claude_decision.get('reasoning', '')[:80]}")
                continue

            claude_conf = claude_decision.get("confidence", 0)
            if claude_conf < Config.MIN_CONFIDENCE:
                logger.info(f"{symbol}: Claude confidence {claude_conf:.2f} < {Config.MIN_CONFIDENCE}")
                continue

            # ── Исполнение ───────────────────────────────────────────────────
            current_val = trader.portfolio_value()
            guard.update_balance(current_val)

            if guard.check_drawdown(current_val):
                await send_circuit_breaker_alert(guard.state.halt_reason, current_val)
                return

            sl_pct = claude_decision.get("sl_pct", trend_sig.stop_loss_pct)
            tp_pct = claude_decision.get("tp_pct", trend_sig.take_profit_pct)
            size = min(stoch.kelly_size_usd, guard.calculate_position_size(current_val, {
                "sl_pct": sl_pct, "tp_pct": tp_pct,
                "confidence": claude_conf,
                "our_probability": stoch.combined_prob,
            }))

            if size < 5:
                logger.info(f"{symbol}: размер позиции ${size:.2f} — слишком мал")
                continue

            direction = "LONG" if stoch_dir == "BUY" else "SHORT"
            sl_price = last_price * (1 - sl_pct) if direction == "LONG" else last_price * (1 + sl_pct)
            tp_price = last_price * (1 + tp_pct) if direction == "LONG" else last_price * (1 - tp_pct)

            pos_id = trader.buy(symbol, size, last_price, sl_price, tp_price, direction)
            guard.position_open()

            # Запись в SQLite
            decision_db_id = db.save_decision({
                "platform": "paper",
                "symbol": symbol,
                "action": stoch_dir,
                "direction": direction,
                "our_prob": stoch.combined_prob,
                "market_price": last_price,
                "edge": stoch.edge,
                "kl_divergence": stoch.kl_divergence,
                "edge_score": stoch.edge_score,
                "claude_confidence": claude_conf,
                "claude_reasoning": claude_decision.get("reasoning", ""),
                "bayesian_prob": stoch.bayesian_prob,
                "gbm_prob": stoch.gbm_prob,
                "mc_ci_lower": stoch.mc_ci_lower,
                "mc_ci_upper": stoch.mc_ci_upper,
                "regime": stoch.regime.value,
                "bet_amount_usd": size,
                "kelly_fraction": stoch.kelly_fraction,
                "entry_price": last_price,
                "stop_loss_price": sl_price,
                "take_profit_price": tp_price,
            })

            market_data["regime"] = stoch.regime.value
            await send_trade_alert(claude_decision, market_data, size)
            logger.info(f"{symbol}: открыта позиция {direction} ${size:.2f} @ {last_price}")

            # Проверяем стопы всех открытых позиций
            for pid, pos in list(trader.positions.items()):
                if pos.symbol != symbol:
                    continue
                if pos.stop_loss and last_price <= pos.stop_loss:
                    trade = trader.close(pid, last_price, "stop_loss")
                    guard.position_close()
                    await send_close_alert(trade)
                elif pos.take_profit and last_price >= pos.take_profit:
                    trade = trader.close(pid, last_price, "take_profit")
                    guard.position_close()
                    await send_close_alert(trade)

        except Exception as e:
            logger.error(f"Ошибка цикла {symbol}: {e}")
            await send_message(f"⚠️ Ошибка {symbol}: {e}")

    # Сохраняем состояние
    state = {
        "positions": trader.to_dict(),
        "risk_guard": guard.to_dict(),
        "defi": {"aave_deposited_usdc": 0},
    }
    save_state(state)

    # Отчёты по расписанию
    now_h = datetime.now(timezone.utc).hour
    now_wd = datetime.now(timezone.utc).weekday()

    if now_h == 21:
        equity_curve = [Config.INITIAL_BALANCE_USD, trader.portfolio_value()]
        await send_daily_report(
            balance=trader.portfolio_value(),
            trades=trader.closed_trades,
            equity_curve=equity_curve,
            regime="see logs",
        )

    if now_h == 21 and now_wd == 6:  # воскресенье
        await send_weekly_report(
            balance=trader.portfolio_value(),
            trades=trader.closed_trades,
            equity_curve=[Config.INITIAL_BALANCE_USD, trader.portfolio_value()],
        )

    await cmd_listener.poll()


async def run():
    logger.info(f"Entropy Phase 1 стартует. Режим: {Config.MODE.upper()}")

    missing = Config.validate()
    if missing:
        logger.warning(f"Отсутствуют ключи: {missing} — работаем в mock-режиме")

    # Инициализация БД
    db.init_db()

    # Загружаем состояние
    state = load_state()
    trader = PaperTrader.from_dict(state.get("positions", {}), Config.INITIAL_BALANCE_USD)
    guard = RiskGuard.from_dict(state.get("risk_guard", {}), Config.INITIAL_BALANCE_USD)
    fetcher = get_market_fetcher()

    cmd_listener = TelegramCommandListener(resume_callback=guard.resume)

    await send_message(
        f"🚀 <b>Entropy Phase 1 запущен</b>\n"
        f"Режим: {Config.MODE.upper()}\n"
        f"Баланс: ${trader.balance:.2f}\n"
        f"Стратегии: S1 Trend + S3 Events"
    )

    interval = Config.CYCLE_INTERVAL_MINUTES * 60

    # Предзагружаем новости и сентимент (обновляем каждые NEWS_FETCH_INTERVAL мин)
    news: list[dict] = []
    sentiment: dict = {}
    news_refresh_counter = 0

    try:
        while not _shutdown.is_set():
            # Обновляем новости каждые N циклов
            if news_refresh_counter == 0:
                try:
                    news = await get_news()
                    sentiment = await fetch_fear_and_greed()
                except Exception as e:
                    logger.error(f"Ошибка загрузки данных: {e}")
                    news = news or []
                    sentiment = sentiment or {"value": 50, "classification": "Neutral"}

            await trading_cycle(fetcher, trader, guard, cmd_listener, news, sentiment)

            news_refresh_counter = (news_refresh_counter + 1) % max(
                1, Config.NEWS_FETCH_INTERVAL_MIN // Config.CYCLE_INTERVAL_MINUTES
            )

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
