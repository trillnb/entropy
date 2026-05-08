"""Monitoring: Telegram-алерты и команды управления."""
import asyncio
from datetime import datetime, timezone
from typing import Callable, Optional

import httpx
from loguru import logger

from config import Config

_BASE = f"https://api.telegram.org/bot{Config.TELEGRAM_BOT_TOKEN}"
_OWNER = Config.TELEGRAM_OWNER_CHAT_ID


# ── Отправка сообщений ────────────────────────────────────────────────────────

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


# ── Форматирование алертов ────────────────────────────────────────────────────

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


def fmt_status(
    balance: float,
    positions: list[dict],
    regime: str,
    uptime_sec: float,
    halted: bool,
) -> str:
    uptime_h = uptime_sec / 3600
    status_icon = "🔴 ОСТАНОВЛЕН" if halted else "🟢 РАБОТАЕТ"
    pos_count = len(positions)
    pos_value = sum(p.get("size_usd", 0) for p in positions)
    return (
        f"📟 <b>ENTROPY — Статус</b>\n\n"
        f"Статус: {status_icon}\n"
        f"Баланс: ${balance:.2f}\n"
        f"Открытых позиций: {pos_count} (${pos_value:.0f})\n"
        f"Режим рынка: {regime}\n"
        f"Uptime: {uptime_h:.1f}ч"
    )


def fmt_positions(positions: list[dict], prices: dict) -> str:
    if not positions:
        return "📋 <b>Открытых позиций нет.</b>"
    lines = ["📋 <b>Открытые позиции:</b>\n"]
    for pos in positions:
        sym = pos.get("symbol", "?")
        side = pos.get("side", "")
        entry = pos.get("entry_price", 0)
        size = pos.get("size_usd", 0)
        current = prices.get(sym, entry)
        pnl_pct = (current - entry) / entry if entry else 0
        if side in ("SHORT", "NO"):
            pnl_pct = -pnl_pct
        pnl_usd = size * pnl_pct
        emoji = "📈" if pnl_usd >= 0 else "📉"
        lines.append(
            f"{emoji} {sym} {side}\n"
            f"   Entry: ${entry:.4f} | Now: ${current:.4f}\n"
            f"   Size: ${size:.0f} | P&L: {pnl_usd:+.2f} USD ({pnl_pct:+.2%})"
        )
    return "\n".join(lines)


def fmt_config() -> str:
    return (
        f"⚙️ <b>ENTROPY — Конфигурация</b>\n\n"
        f"Режим: {Config.MODE}\n"
        f"Баланс старт: ${Config.INITIAL_BALANCE_USD:.0f}\n"
        f"Макс позиция: {Config.MAX_POSITION_PCT:.0%}\n"
        f"Риск на сделку: {Config.RISK_PER_TRADE_PCT:.0%}\n"
        f"Kelly fraction: {Config.KELLY_FRACTION}\n"
        f"Min edge: {Config.MIN_EDGE:.0%}\n"
        f"Min confidence: {Config.MIN_CONFIDENCE:.0%}\n"
        f"Min KL: {Config.MIN_KL_DIVERGENCE}\n"
        f"Max drawdown: {Config.MAX_DRAWDOWN_PCT:.0%}\n"
        f"Max позиций: {Config.MAX_OPEN_POSITIONS}\n"
        f"Модель: {Config.CLAUDE_MODEL_ANALYST}\n"
        f"Цикл: {Config.CYCLE_INTERVAL_MINUTES} мин"
    )


# ── Отправка алертов ──────────────────────────────────────────────────────────

async def send_trade_alert(decision: dict, market_data: dict, size_usd: float):
    await send_message(fmt_trade_alert(decision, market_data, size_usd))


async def send_close_alert(trade: dict):
    await send_message(fmt_close_alert(trade))


async def send_circuit_breaker_alert(reason: str, balance: float):
    await send_message(fmt_circuit_breaker_alert(reason, balance))


async def send_error_alert(error: str):
    await send_message(f"⚠️ <b>ENTROPY ERROR</b>\n{error}")


# ── Команды (Phase 2) ─────────────────────────────────────────────────────────

class TelegramCommandListener:
    """
    Слушает команды от владельца и выполняет их.

    Инжектируемые колбэки позволяют управлять системой из telegram_bot.py
    без циклических импортов.

    Команды:
      /status    — баланс, позиции, режим, uptime
      /positions — детальный список позиций с P&L
      /report    — недельный отчёт
      /stop      — приостановить торговлю
      /resume    — возобновить (сброс circuit breaker)
      /config    — показать параметры Config
    """

    def __init__(
        self,
        resume_callback: Optional[Callable] = None,
        stop_callback: Optional[Callable] = None,
        get_status_callback: Optional[Callable] = None,
        get_positions_callback: Optional[Callable] = None,
        get_report_callback: Optional[Callable] = None,
        started_at: Optional[datetime] = None,
    ):
        self._resume_cb = resume_callback
        self._stop_cb = stop_callback
        self._get_status_cb = get_status_callback
        self._get_positions_cb = get_positions_callback
        self._get_report_cb = get_report_callback
        self._started_at = started_at or datetime.now(timezone.utc).replace(tzinfo=None)
        self._offset = 0

    @property
    def _uptime_sec(self) -> float:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return (now - self._started_at).total_seconds()

    async def poll_forever(self, interval: float = 2.0):
        """Запускать в asyncio.create_task() — бесконечный long-polling."""
        logger.info("Telegram command listener запущен")
        while True:
            await self.poll()
            await asyncio.sleep(interval)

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
            logger.warning(f"Telegram: сообщение от неизвестного chat_id={chat_id}")
            return
        text = (msg.get("text") or "").strip()
        cmd = text.split()[0].lower() if text else ""

        handlers = {
            "/status":    self._cmd_status,
            "/positions": self._cmd_positions,
            "/report":    self._cmd_report,
            "/stop":      self._cmd_stop,
            "/resume":    self._cmd_resume,
            "/config":    self._cmd_config,
            "/help":      self._cmd_help,
        }

        handler = handlers.get(cmd)
        if handler:
            logger.info(f"Telegram команда: {cmd}")
            await handler(chat_id)
        elif text:
            await send_message(
                "Неизвестная команда. Доступны:\n"
                "/status /positions /report /stop /resume /config /help",
                chat_id,
            )

    async def _cmd_status(self, chat_id: int):
        if self._get_status_cb:
            data = await _maybe_await(self._get_status_cb())
            text = fmt_status(
                balance=data.get("balance", 0),
                positions=data.get("positions", []),
                regime=data.get("regime", "UNKNOWN"),
                uptime_sec=self._uptime_sec,
                halted=data.get("halted", False),
            )
        else:
            text = fmt_status(0, [], "UNKNOWN", self._uptime_sec, False)
        await send_message(text, chat_id)

    async def _cmd_positions(self, chat_id: int):
        if self._get_positions_cb:
            data = await _maybe_await(self._get_positions_cb())
            positions = data.get("positions", [])
            prices = data.get("prices", {})
        else:
            positions, prices = [], {}
        await send_message(fmt_positions(positions, prices), chat_id)

    async def _cmd_report(self, chat_id: int):
        if self._get_report_cb:
            text = await _maybe_await(self._get_report_cb())
        else:
            text = "Нет данных для отчёта."
        await send_message(text, chat_id)

    async def _cmd_stop(self, chat_id: int):
        if self._stop_cb:
            await _maybe_await(self._stop_cb())
            await send_message("🛑 Торговля приостановлена. /resume для возобновления.", chat_id)
        else:
            await send_message("stop_callback не задан.", chat_id)

    async def _cmd_resume(self, chat_id: int):
        if self._resume_cb:
            await _maybe_await(self._resume_cb())
            await send_message("✅ Торговля возобновлена.", chat_id)
        else:
            await send_message("resume_callback не задан.", chat_id)

    async def _cmd_config(self, chat_id: int):
        await send_message(fmt_config(), chat_id)

    async def _cmd_help(self, chat_id: int):
        text = (
            "🤖 <b>ENTROPY — Команды</b>\n\n"
            "/status    — баланс, позиции, режим рынка, uptime\n"
            "/positions — список позиций с текущим P&amp;L\n"
            "/report    — метрики за последние 7 дней\n"
            "/stop      — приостановить торговлю\n"
            "/resume    — возобновить после остановки\n"
            "/config    — текущие параметры системы"
        )
        await send_message(text, chat_id)


async def _maybe_await(result):
    """Вызывает await если result — корутина, иначе возвращает как есть."""
    if asyncio.iscoroutine(result):
        return await result
    return result
