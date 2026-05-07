"""Risk Guard — самый критичный модуль. Работает независимо от остального."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from loguru import logger

from config import Config
from entropy.risk.position_sizing import fixed_risk_size, kelly_size, blend_sizes


@dataclass
class RiskState:
    peak_balance: float
    trading_halted: bool = False
    halt_reason: str = ""
    halt_at: Optional[str] = None
    open_positions_count: int = 0


class RiskGuard:
    def __init__(self, initial_balance: float):
        self.state = RiskState(peak_balance=initial_balance)

    def update_balance(self, current_balance: float):
        if current_balance > self.state.peak_balance:
            self.state.peak_balance = current_balance

    def check_drawdown(self, current_balance: float) -> bool:
        """Возвращает True если нужно остановить торговлю."""
        if self.state.peak_balance <= 0:
            return False
        drawdown = (self.state.peak_balance - current_balance) / self.state.peak_balance
        if drawdown >= Config.MAX_DRAWDOWN_PCT:
            self._trigger_circuit_breaker(
                f"Max drawdown {drawdown:.1%} >= {Config.MAX_DRAWDOWN_PCT:.1%}"
            )
            return True
        return False

    def _trigger_circuit_breaker(self, reason: str):
        self.state.trading_halted = True
        self.state.halt_reason = reason
        self.state.halt_at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        logger.error(f"CIRCUIT BREAKER TRIGGERED: {reason}")

    def can_trade(self) -> tuple[bool, str]:
        """Возвращает (можно ли торговать, причина отказа)."""
        if self.state.trading_halted:
            return False, f"Circuit breaker: {self.state.halt_reason}"
        if self.state.open_positions_count >= Config.MAX_OPEN_POSITIONS:
            return False, f"Max positions ({Config.MAX_OPEN_POSITIONS}) reached"
        return True, ""

    def resume(self):
        """Ручной сброс circuit breaker (только через Telegram /resume или state.json)."""
        self.state.trading_halted = False
        self.state.halt_reason = ""
        self.state.halt_at = None
        logger.warning("Circuit breaker сброшен вручную")

    def position_open(self):
        self.state.open_positions_count += 1

    def position_close(self):
        self.state.open_positions_count = max(0, self.state.open_positions_count - 1)

    def calculate_position_size(
        self,
        balance: float,
        decision: dict,
    ) -> float:
        """Итоговый размер позиции с учётом всех ограничений."""
        can, reason = self.can_trade()
        if not can:
            logger.warning(f"can_trade=False: {reason}")
            return 0.0

        sl_pct = decision.get("sl_pct", Config.STOP_LOSS_DEFAULT_PCT)
        confidence = decision.get("confidence", 0.5)
        our_prob = decision.get("our_probability", 0.5)

        fixed = fixed_risk_size(balance, sl_pct)
        tp_pct = decision.get("tp_pct", Config.TAKE_PROFIT_DEFAULT_PCT)
        win_mult = tp_pct / sl_pct if sl_pct > 0 else 3.0
        kelly = kelly_size(balance, our_prob, win_mult)

        size = blend_sizes(fixed, kelly, alpha=confidence)
        size = min(size, balance * Config.MAX_POSITION_PCT)

        logger.info(
            f"Position size: fixed={fixed:.2f}, kelly={kelly:.2f}, "
            f"final={size:.2f} ({size/balance:.1%} баланса)"
        )
        return round(size, 2)

    def to_dict(self) -> dict:
        return {
            "peak_balance": self.state.peak_balance,
            "trading_halted": self.state.trading_halted,
            "halt_reason": self.state.halt_reason,
            "halt_at": self.state.halt_at,
            "open_positions_count": self.state.open_positions_count,
        }

    @classmethod
    def from_dict(cls, data: dict, initial_balance: float) -> "RiskGuard":
        guard = cls(initial_balance)
        guard.state.peak_balance = data.get("peak_balance", initial_balance)
        guard.state.trading_halted = data.get("trading_halted", False)
        guard.state.halt_reason = data.get("halt_reason", "")
        guard.state.halt_at = data.get("halt_at")
        guard.state.open_positions_count = data.get("open_positions_count", 0)
        return guard
