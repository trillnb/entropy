"""Entropy — точка входа."""
import asyncio
import os
import signal
import time
from datetime import datetime, timezone

from loguru import logger

from config import Config
from entropy import db
from entropy.data.macro import fetch_all as fetch_macro, macro_regime_signal
from entropy.data.market import get_market_fetcher
from entropy.data.news import get_news
from entropy.data.sentiment import fetch_fear_and_greed
from entropy.brain.pipeline import run_decision_pipeline
from entropy.defi.yield_manager import DeFiYieldManager
from entropy.execution.paper_trader import PaperTrader
from entropy.execution.state import load_state, save_state
from entropy.monitoring import metrics_exporter
from entropy.monitoring.health import init as init_health, run_server as run_health
from entropy.monitoring.reporter import send_daily_report, send_weekly_report
from entropy.monitoring.telegram_bot import (
    TelegramCommandListener,
    send_circuit_breaker_alert,
    send_close_alert,
    send_message,
    send_trade_alert,
)
from entropy.learning.learner import EntropyLearner
from entropy.risk.guard import RiskGuard
from entropy.risk.portfolio import EntropyPortfolioManager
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


# ── Состояние системы (для колбэков Telegram) ─────────────────────────────────

class SystemState:
    def __init__(self):
        self.trader: PaperTrader = None
        self.guard: RiskGuard = None
        self.portfolio: EntropyPortfolioManager = None
        self.defi: DeFiYieldManager = None
        self.regime: str = "UNKNOWN"
        self.equity_curve: list[float] = []
        self.halted: bool = False

    def to_status_dict(self) -> dict:
        balance = self.trader.portfolio_value() if self.trader else 0
        positions = [
            {
                "symbol": p.symbol,
                "side": p.side,
                "size_usd": p.size_usd,
                "entry_price": p.entry_price,
            }
            for p in (self.trader.positions.values() if self.trader else [])
        ]
        return {
            "balance": balance,
            "positions": positions,
            "regime": self.regime,
            "halted": self.guard.state.trading_halted if self.guard else False,
            "mode": Config.MODE,
            "open_positions": len(positions),
        }

    def to_positions_dict(self) -> dict:
        if not self.trader:
            return {"positions": [], "prices": {}}
        positions = [
            {
                "symbol": p.symbol,
                "side": p.side,
                "size_usd": p.size_usd,
                "entry_price": p.entry_price,
            }
            for p in self.trader.positions.values()
        ]
        return {"positions": positions, "prices": {}}

    async def get_report_text(self) -> str:
        if not self.trader:
            return "Нет данных."
        from entropy.monitoring.metrics import summary
        stats = summary(self.trader.closed_trades, self.equity_curve or None)
        return (
            f"📈 <b>Отчёт за 7 дней</b>\n\n"
            f"Баланс: ${self.trader.portfolio_value():.2f}\n"
            f"Сделок: {stats['total_trades']}\n"
            f"Win Rate: {stats['win_rate']:.1%}\n"
            f"Sharpe: {stats['sharpe']:.2f}\n"
            f"Profit Factor: {stats['profit_factor']:.2f}\n"
            f"Max Drawdown: {stats['max_drawdown']:.1%}\n"
            f"Total P&L: {stats['total_pnl_usd']:+.2f} USD"
        )

    async def stop_trading(self):
        if self.guard:
            self.guard._trigger_circuit_breaker("Остановлено вручную через /stop")
        self.halted = True
        logger.warning("Торговля остановлена вручную")

    async def resume_trading(self):
        if self.guard:
            self.guard.resume()
        self.halted = False
        logger.info("Торговля возобновлена")


_sys = SystemState()


# ── Основной торговый цикл ────────────────────────────────────────────────────

async def trading_cycle(fetcher, news: list[dict], sentiment: dict, macro: dict):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    trader = _sys.trader
    guard  = _sys.guard

    val = trader.portfolio_value()
    _sys.equity_curve.append(val)

    logger.info(f"=== Цикл {now.isoformat()} | Баланс: ${val:.2f} ===")

    # Обновляем Prometheus метрики
    from entropy.monitoring.metrics import summary, max_drawdown
    stats = summary(trader.closed_trades, _sys.equity_curve)
    metrics_exporter.update(
        balance=trader.balance,
        equity=val,
        open_positions=len(trader.positions),
        pnl_total=stats["total_pnl_usd"],
        win_rate=stats["win_rate"],
        sharpe=stats["sharpe"],
        max_drawdown=stats["max_drawdown"],
        trading_halted=guard.state.trading_halted,
        regime=_sys.regime,
        aave_deposited=(_sys.defi._deposited_usdc if _sys.defi else 0),
    )

    # Снепшот в БД
    db.save_snapshot({
        "total_value": val,
        "cash_balance": trader.balance,
        "positions_value": val - trader.balance,
        "peak_value": guard.state.peak_balance,
        "drawdown_pct": (guard.state.peak_balance - val) / guard.state.peak_balance
        if guard.state.peak_balance > 0 else 0,
        "regime": _sys.regime,
    })

    can, reason = guard.can_trade()
    if not can:
        logger.warning(f"Торговля пропущена: {reason}")
        return

    # DeFi: кладём свободные USDC в Aave если достаточно
    if _sys.defi and Config.DEFI_ENABLED:
        try:
            if await _sys.defi.should_deposit(trader.balance):
                await _sys.defi.deposit(trader.balance - Config.MIN_IDLE_USDC_FOR_DEFI)
            alert = await _sys.defi.check_apy_alert()
            if alert:
                await send_message(alert)
        except Exception as e:
            logger.warning(f"DeFi error: {e}")

    for symbol in SYMBOLS:
        t0 = time.monotonic()
        try:
            df = await fetcher.fetch_ohlcv(symbol, timeframe=Config.MAIN_TIMEFRAME)
            ob = await fetcher.fetch_order_book(symbol)
            last_price = float(df["close"].iloc[-1])

            latency = time.monotonic() - t0
            metrics_exporter.update(api_latency_sec=latency)

            # Stochastic pipeline
            stoch = stochastic_decision_pipeline(
                df=df, news=news,
                market_price=last_price,
                balance=val,
                prior_prob=0.5,
                is_prediction_market=False,
            )

            # Стратегия S1: Trend Following
            trend_sig = trend_following.generate_signal(df)

            if not stoch.should_trade or trend_sig.action == "HOLD":
                logger.info(f"{symbol}: HOLD")
                continue

            if stoch.direction != trend_sig.action:
                logger.info(f"{symbol}: stoch/trend расхождение → HOLD")
                continue

            # Claude финальная проверка
            market_data = {
                "symbol": symbol, "description": symbol,
                "platform": "paper" if Config.is_paper() else "bybit",
                "ohlcv": df, "order_book": ob,
                "market_price": ob["bid"],
                "market_price_raw": str(last_price),
                "bayesian_prob": stoch.bayesian_prob,
                "regime": stoch.regime.value,
            }
            t_claude = time.monotonic()
            claude_decision = await run_decision_pipeline(
                market_data, news, sentiment,
                edge_analysis={
                    "kl_divergence": stoch.kl_divergence,
                    "score": stoch.edge_score,
                    "edge": stoch.edge,
                },
            )
            metrics_exporter.update(api_latency_sec=time.monotonic() - t_claude)

            if claude_decision["action"] == "HOLD":
                continue
            claude_conf = claude_decision.get("confidence", 0)
            if claude_conf < Config.MIN_CONFIDENCE:
                continue

            # Риск-менеджмент
            guard.update_balance(val)
            if guard.check_drawdown(val):
                await send_circuit_breaker_alert(guard.state.halt_reason, val)
                return

            # Проверяем корреляционный фильтр
            can_open, open_reason = _sys.portfolio.can_open(symbol, 0)
            if not can_open:
                logger.info(f"{symbol}: portfolio фильтр — {open_reason}")
                continue

            sl_pct = claude_decision.get("sl_pct", trend_sig.stop_loss_pct)
            tp_pct = claude_decision.get("tp_pct", trend_sig.take_profit_pct)
            size = min(
                stoch.kelly_size_usd,
                guard.calculate_position_size(val, {
                    "sl_pct": sl_pct, "tp_pct": tp_pct,
                    "confidence": claude_conf,
                    "our_probability": stoch.combined_prob,
                }),
            )
            if size < 5:
                continue

            direction = "LONG" if stoch.direction == "BUY" else "SHORT"
            sl_price = last_price * (1 - sl_pct if direction == "LONG" else 1 + sl_pct)
            tp_price = last_price * (1 + tp_pct if direction == "LONG" else 1 - tp_pct)

            pos_id = trader.buy(symbol, size, last_price, sl_price, tp_price, direction)
            guard.position_open()
            _sys.portfolio.open_position(
                pos_id, symbol, "trend", direction, last_price, size, sl_price, tp_price
            )

            db.save_decision({
                "platform": Config.MODE, "symbol": symbol,
                "action": stoch.direction, "direction": direction,
                "our_prob": stoch.combined_prob, "market_price": last_price,
                "edge": stoch.edge, "kl_divergence": stoch.kl_divergence,
                "edge_score": stoch.edge_score,
                "claude_confidence": claude_conf,
                "claude_reasoning": claude_decision.get("reasoning", ""),
                "bayesian_prob": stoch.bayesian_prob,
                "gbm_prob": stoch.gbm_prob,
                "mc_ci_lower": stoch.mc_ci_lower,
                "mc_ci_upper": stoch.mc_ci_upper,
                "regime": stoch.regime.value, "bet_amount_usd": size,
                "kelly_fraction": stoch.kelly_fraction,
                "entry_price": last_price,
                "stop_loss_price": sl_price, "take_profit_price": tp_price,
            })

            market_data["regime"] = stoch.regime.value
            await send_trade_alert(claude_decision, market_data, size)

            # Проверяем стопы
            open_before = len(trader.positions)
            trader.check_stops({symbol: last_price})
            for _ in range(open_before - len(trader.positions)):
                guard.position_close()

        except Exception as e:
            logger.error(f"Ошибка цикла {symbol}: {e}")
            await send_message(f"⚠️ Ошибка {symbol}: {e}")

    # Сохраняем состояние
    save_state({
        "positions": trader.to_dict(),
        "risk_guard": guard.to_dict(),
        "portfolio": _sys.portfolio.to_dict(),
        "defi": _sys.defi.to_state_dict() if _sys.defi else {},
    })

    # Отчёты по расписанию
    from entropy.monitoring.reporter import send_calibration_report
    now_utc = datetime.now(timezone.utc)
    now_h   = now_utc.hour
    now_wd  = now_utc.weekday()   # 6 = воскресенье

    if now_h == 21:
        await send_daily_report(trader.portfolio_value(), trader.closed_trades,
                                _sys.equity_curve, _sys.regime)

    if now_h == 21 and now_wd == 6:
        await send_weekly_report(trader.portfolio_value(), trader.closed_trades,
                                 _sys.equity_curve)
        # Self-learning: еженедельный анализ калибровки Claude
        try:
            analysis = learner.run_weekly_analysis()
            await send_calibration_report(analysis)
        except Exception as e:
            logger.error(f"EntropyLearner error: {e}")


# ── Запуск ────────────────────────────────────────────────────────────────────

async def run():
    logger.info(f"Entropy стартует. Режим: {Config.MODE.upper()}")

    missing = Config.validate()
    if missing:
        logger.warning(f"Отсутствуют ключи: {missing} — mock-режим")

    db.init_db()
    state = load_state()

    _sys.trader    = PaperTrader.from_dict(state.get("positions", {}), Config.INITIAL_BALANCE_USD)
    _sys.guard     = RiskGuard.from_dict(state.get("risk_guard", {}), Config.INITIAL_BALANCE_USD)
    _sys.portfolio = EntropyPortfolioManager(Config.INITIAL_BALANCE_USD)
    _sys.portfolio.update_from_dict(state.get("portfolio", {}))
    _sys.defi      = DeFiYieldManager()
    _sys.defi.from_state_dict(state.get("defi", {}))

    learner = EntropyLearner()
    fetcher = get_market_fetcher()

    # Telegram команды с колбэками
    cmd_listener = TelegramCommandListener(
        resume_callback=_sys.resume_trading,
        stop_callback=_sys.stop_trading,
        get_status_callback=_sys.to_status_dict,
        get_positions_callback=_sys.to_positions_dict,
        get_report_callback=_sys.get_report_text,
        started_at=_start_time.replace(tzinfo=None),
    )

    # Инициализируем health endpoint
    init_health(get_state_callback=_sys.to_status_dict)

    await send_message(
        f"🚀 <b>Entropy запущен</b>\n"
        f"Режим: {Config.MODE.upper()}\n"
        f"Баланс: ${_sys.trader.balance:.2f}"
    )

    news: list[dict] = []
    sentiment: dict = {}
    macro: dict = {}
    news_counter = 0
    interval = Config.CYCLE_INTERVAL_MINUTES * 60

    try:
        while not _shutdown.is_set():
            if news_counter == 0:
                try:
                    news = await get_news()
                    sentiment = await fetch_fear_and_greed()
                    macro = await fetch_macro()
                    _sys.regime = macro_regime_signal(macro)
                    logger.info(f"Макро-режим: {_sys.regime}")
                except Exception as e:
                    logger.error(f"Данные: {e}")
                    news = news or []
                    sentiment = sentiment or {"value": 50}
                    macro = macro or {}

            await trading_cycle(fetcher, news, sentiment, macro)
            await cmd_listener.poll()

            news_counter = (news_counter + 1) % max(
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

    health_runner = await run_health()
    from entropy.monitoring.metrics_exporter import run_exporter
    prom_runner = await run_exporter()

    try:
        await run()
    finally:
        await health_runner.cleanup()
        await prom_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
