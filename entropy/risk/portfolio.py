"""Portfolio-уровень: агрегирование позиций и мульти-стратегийный учёт."""
from datetime import datetime, timezone
from typing import Optional

import numpy as np
from loguru import logger

from config import Config


class EntropyPortfolioManager:
    """
    Управляет позициями сразу нескольких стратегий.

    Ответственности:
    - Общий учёт позиций и денежного баланса
    - Корреляционный фильтр (R7 из ТЗ)
    - Распределение лимитов между стратегиями
    - Агрегированные метрики для отчётности
    """

    def __init__(self, initial_balance: float):
        self.cash = initial_balance
        self.initial_balance = initial_balance
        # pos_id → {symbol, strategy, side, entry_price, size_usd, opened_at, ...}
        self.positions: dict[str, dict] = {}
        self._returns_history: list[float] = []   # почасовые доходности для Sharpe

    # ── Стоимость портфеля ────────────────────────────────────────────────────

    def total_value(self, prices: Optional[dict] = None) -> float:
        """Общая стоимость: кэш + все позиции mark-to-market."""
        pos_value = 0.0
        for pos in self.positions.values():
            entry = pos["entry_price"]
            current = prices.get(pos["symbol"], entry) if prices else entry
            diff = current - entry
            if pos.get("side") in ("SHORT", "NO"):
                diff = -diff
            size = pos["size_usd"]
            pos_value += size * (1 + diff / entry) if entry else size
        return self.cash + pos_value

    def unrealized_pnl(self, prices: dict) -> float:
        return self.total_value(prices) - self.cash - sum(
            p["size_usd"] for p in self.positions.values()
        )

    # ── Управление позициями ──────────────────────────────────────────────────

    def open_position(
        self,
        pos_id: str,
        symbol: str,
        strategy: str,
        side: str,
        entry_price: float,
        size_usd: float,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> bool:
        """
        Регистрируем открытие позиции.
        Возвращает False если баланса не хватает.
        """
        if size_usd > self.cash:
            logger.warning(
                f"Portfolio: недостаточно кэша ({self.cash:.2f} < {size_usd:.2f})"
            )
            return False
        self.cash -= size_usd
        self.positions[pos_id] = {
            "pos_id": pos_id,
            "symbol": symbol,
            "strategy": strategy,
            "side": side,
            "entry_price": entry_price,
            "size_usd": size_usd,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "opened_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }
        logger.info(
            f"Portfolio open: {strategy}/{symbol} {side} "
            f"${size_usd:.0f} @ {entry_price:.4f}"
        )
        return True

    def close_position(
        self,
        pos_id: str,
        exit_price: float,
        reason: str = "manual",
    ) -> Optional[dict]:
        """Закрываем позицию, возвращаем trade-словарь."""
        pos = self.positions.pop(pos_id, None)
        if pos is None:
            logger.warning(f"Portfolio: позиция {pos_id} не найдена")
            return None
        diff = exit_price - pos["entry_price"]
        if pos["side"] in ("SHORT", "NO"):
            diff = -diff
        pnl_pct = diff / pos["entry_price"] if pos["entry_price"] else 0
        pnl_usd = pos["size_usd"] * pnl_pct
        self.cash += pos["size_usd"] + pnl_usd
        trade = {
            **pos,
            "exit_price": exit_price,
            "pnl_usd": pnl_usd,
            "pnl_pct": pnl_pct,
            "reason": reason,
            "closed_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }
        logger.info(
            f"Portfolio close: {pos['strategy']}/{pos['symbol']} "
            f"pnl={pnl_usd:+.2f} USD ({pnl_pct:+.2%}) | {reason}"
        )
        return trade

    # ── Лимиты и фильтры ──────────────────────────────────────────────────────

    def can_open(self, symbol: str, size_usd: float) -> tuple[bool, str]:
        """
        Проверяет все ограничения перед открытием позиции.
        Returns: (разрешено, причина_отказа)
        """
        # Кэша достаточно
        if size_usd > self.cash:
            return False, f"Недостаточно кэша: ${self.cash:.0f} < ${size_usd:.0f}"

        # Макс позиций
        if len(self.positions) >= Config.MAX_OPEN_POSITIONS:
            return False, f"Лимит позиций: {len(self.positions)}/{Config.MAX_OPEN_POSITIONS}"

        # Размер позиции не превышает лимит от общей стоимости
        total = self.total_value()
        if total > 0 and size_usd / total > Config.MAX_POSITION_PCT:
            return False, (
                f"Позиция {size_usd/total:.1%} > лимита {Config.MAX_POSITION_PCT:.0%}"
            )

        # Корреляционный фильтр
        if not self.correlation_ok(symbol):
            return False, f"Корреляционный фильтр: {symbol} уже в портфеле"

        return True, ""

    def correlation_ok(self, new_symbol: str, max_corr: float = 0.7) -> bool:
        """
        R7: не открываем позиции с корреляцией > 0.7.

        Phase 2: эвристика — не дублируем один актив.
        Phase 3: заменить на реальную корреляционную матрицу из исторических данных.
        """
        base = new_symbol.split("/")[0].upper()  # "BTC" из "BTC/USDT"
        for pos in self.positions.values():
            pos_base = pos["symbol"].split("/")[0].upper()
            if pos_base == base:
                logger.warning(f"Корреляционный фильтр: {new_symbol} уже есть {pos_base}")
                return False
        return True

    def strategy_allocation(self) -> dict[str, float]:
        """Распределение капитала по стратегиям (в USD)."""
        alloc: dict[str, float] = {}
        for pos in self.positions.values():
            strategy = pos.get("strategy", "unknown")
            alloc[strategy] = alloc.get(strategy, 0) + pos["size_usd"]
        return alloc

    def strategy_limit_ok(self, strategy: str, size_usd: float) -> bool:
        """
        Ни одна стратегия не может занимать более 40% портфеля.
        Защита от концентрации в одной стратегии.
        """
        total = self.total_value()
        if total <= 0:
            return True
        alloc = self.strategy_allocation()
        current = alloc.get(strategy, 0)
        after = (current + size_usd) / total
        if after > 0.40:
            logger.warning(
                f"Лимит стратегии {strategy}: {after:.1%} > 40%"
            )
            return False
        return True

    # ── Метрики ───────────────────────────────────────────────────────────────

    def snapshot(self, prices: Optional[dict] = None) -> dict:
        """Полный снепшот состояния портфеля."""
        total = self.total_value(prices)
        return {
            "total_value": round(total, 2),
            "cash": round(self.cash, 2),
            "positions_value": round(total - self.cash, 2),
            "open_positions": len(self.positions),
            "return_pct": (total - self.initial_balance) / self.initial_balance,
            "strategy_allocation": self.strategy_allocation(),
            "ts": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    def record_hourly_return(self, prices: Optional[dict] = None):
        """Вызывать раз в час для расчёта Sharpe из equity curve."""
        total = self.total_value(prices)
        if self._returns_history:
            prev = self._returns_history[-1]
            ret = (total - prev) / prev if prev > 0 else 0
            self._returns_history.append(total)
            return ret
        self._returns_history.append(total)
        return 0.0

    def sharpe(self, periods_per_year: int = 8760) -> float:
        """Sharpe Ratio по накопленной equity curve."""
        if len(self._returns_history) < 3:
            return 0.0
        arr = np.array(self._returns_history)
        returns = np.diff(arr) / arr[:-1]
        std = np.std(returns)
        if std == 0:
            return 0.0
        return float(np.mean(returns) / std * np.sqrt(periods_per_year))

    # ── Персистентность ───────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "cash": self.cash,
            "initial_balance": self.initial_balance,
            "positions": self.positions,
        }

    def update_from_dict(self, data: dict):
        self.cash = data.get("cash", self.cash)
        self.initial_balance = data.get("initial_balance", self.initial_balance)
        self.positions = data.get("positions", {})
