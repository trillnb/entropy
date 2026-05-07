"""Monitoring: Telegram-алерты и команды управления."""
import asyncio
from typing import Optional, Callable

import httpx
from loguru import logger

from config import Config

_BASE = f"https://api.telegram.org/bot{Config.TELEGRAM_BOT_TOKEN}"
_OWNER = Config.TELEGRAM_OWNER_CHAT_ID


async def send_message(text: str, chat_id: Optional[int] = None) -> bool:
    if not Config.TELEGRAM_BOT_TOKEN:
        logger.debug(f"Telegram (stub): {text[:100]}")
        return False
    cid = chat_id or _OWNER
    if not cid:
        return False
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.post(
                f"{_BASE}/sendMessage",
                json={"chat_id": cid, "text": text, "parse_mode": "HTML"},
            )
            return r.status_code == 200
    except Exception as e:
        logger.warning(f"Telegram send error: {e}")
        return False


def fmt_trade_alert(decision: dict, market_data: dict, size_usd: float) -> str:
    symbol = market_data.get("description", market_data.get("symbol", ""))
    platform = market_data.get("platform", "crypto")
    action = decision.get("action", "HOLD")
    direction = decision.get("direction", "")
    our_prob = decision.get("our_probability", 0.5)
    market_price = market_data.get("market_price", 0)
    confidence = decision.get("confidence", 0)
    regime = market_data.get("regime", "UNKNOWN")
    kl = decision.get("kl_divergence", 0)
    score = decision.get("edge_score", 0)
    edge = decision.get("edge", our_prob - market_price)

    return (
        f"🎯 <b>ENTROPY — Новая позиция</b>\n\n"
        f"Рынок:     {symbol}\n"
        f"Платформа: {platform}\n"
        f"Действие:  {action} {direction}\n"
        f"Наша оценка: {our_prob:.0%}\n"
        f"Рыночная цена: {market_price:.0%}\n"
        f"Edge: {edge:+.0%} | KL: {kl:.3f} | Score: {score:.1f}/10\n"
        f"Размер ставки: ${size_usd:.0f}\n"
        f"Режим рынка: {regime}\n"
        f"Уверенность Claude: {confidence:.0%}"
    )


def fmt_close_alert(trade: dict) -> str:
    pnl = trade.get("pnl_usd", 0)
    pnl_pct = trade.get("pnl_pct", 0)
    emoji = "✅" if pnl >= 0 else "❌"
    return (
        f"{emoji} <b>ENTROPY — Закрытие позиции</b>\n\n"
        f"Актив: {trade.get('symbol', '')}\n"
        f"P&L: {pnl:+.2f} USD ({pnl_pct:+.2%})\n"
        f"Причина: {trade.get('reason', '')}"
    )


def fmt_circuit_breaker_alert(reason: str, balance: float) -> str:
    return (
        f"🚨 <b>CIRCUIT BREAKER TRIGGERED</b>\n\n"
        f"Причина: {reason}\n"
        f"Баланс: ${balance:.2f}\n"
        f"Торговля остановлена. Введи /resume для возобновления."
    )


async def send_trade_alert(decision: dict, market_data: dict, size_usd: float):
    text = fmt_trade_alert(decision, market_data, size_usd)
    await send_message(text)


async def send_close_alert(trade: dict):
    text = fmt_close_alert(trade)
    await send_message(text)


async def send_circuit_breaker_alert(reason: str, balance: float):
    text = fmt_circuit_breaker_alert(reason, balance)
    await send_message(text)


async def send_error_alert(error: str):
    await send_message(f"⚠️ <b>ENTROPY ERROR</b>\n{error}")


class TelegramCommandListener:
    """Слушатель команд (Phase 2). Для Phase 0 — заглушка."""

    def __init__(self, resume_callback: Optional[Callable] = None):
        self._resume_cb = resume_callback
        self._offset = 0

    async def poll(self):
        if not Config.TELEGRAM_BOT_TOKEN:
            return
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{_BASE}/getUpdates",
                    params={"offset": self._offset, "timeout": 5},
                )
                updates = r.json().get("result", [])
                for upd in updates:
                    self._offset = upd["update_id"] + 1
                    await self._handle(upd)
        except Exception as e:
            logger.warning(f"Telegram poll error: {e}")

    async def _handle(self, upd: dict):
        msg = upd.get("message", {})
        chat_id = msg.get("chat", {}).get("id")
        if chat_id != _OWNER:
            return
        text = msg.get("text", "")
        if text == "/resume" and self._resume_cb:
            self._resume_cb()
            await send_message("✅ Торговля возобновлена.", chat_id)
        elif text == "/status":
            await send_message("ℹ️ Entropy работает. /positions /report", chat_id)
