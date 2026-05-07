"""Ежедневные и еженедельные отчёты."""
from datetime import datetime, timezone

from loguru import logger

from entropy.monitoring import metrics as m
from entropy.monitoring.telegram_bot import send_message


async def send_daily_report(
    balance: float,
    trades: list[dict],
    equity_curve: list[float],
    regime: str = "UNKNOWN",
):
    stats = m.summary(trades, equity_curve)
    today_trades = [
        t for t in trades
        if t.get("closed_at", "")[:10] == datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d")
    ]
    today_pnl = sum(t.get("pnl_usd", 0) for t in today_trades)
    text = (
        f"📊 <b>ENTROPY — Дневной отчёт</b> {datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d')}\n\n"
        f"Баланс: ${balance:.2f}\n"
        f"P&L сегодня: {today_pnl:+.2f} USD ({len(today_trades)} сделок)\n"
        f"Win Rate: {stats['win_rate']:.1%}\n"
        f"Max Drawdown: {stats['max_drawdown']:.1%}\n"
        f"Режим рынка: {regime}\n"
        f"Всего сделок: {stats['total_trades']}"
    )
    await send_message(text)
    logger.info("Дневной отчёт отправлен")


async def send_weekly_report(
    balance: float,
    trades: list[dict],
    equity_curve: list[float],
):
    stats = m.summary(trades, equity_curve)
    text = (
        f"📈 <b>ENTROPY — Недельный отчёт</b>\n\n"
        f"Баланс: ${balance:.2f}\n"
        f"Всего сделок: {stats['total_trades']}\n"
        f"Win Rate: {stats['win_rate']:.1%}\n"
        f"Sharpe: {stats['sharpe']:.2f}\n"
        f"Sortino: {stats['sortino']:.2f}\n"
        f"Profit Factor: {stats['profit_factor']:.2f}\n"
        f"Max Drawdown: {stats['max_drawdown']:.1%}\n"
        f"Total P&L: {stats['total_pnl_usd']:+.2f} USD"
    )
    await send_message(text)
    logger.info("Недельный отчёт отправлен")
