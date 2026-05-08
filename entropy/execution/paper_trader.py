"""Paper Trading симулятор — все вызовы идут сюда, не на биржу."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from loguru import logger


@dataclass
class PaperPosition:
    id: str
    symbol: str
    side: str        # LONG | SHORT | YES | NO
    entry_price: float
    size_usd: float
    stop_loss: Optional[float]
    take_profit: Optional[float]
    opened_at: str = field(default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat())
    platform: str = "paper"


class PaperTrader:
    def __init__(self, initial_balance: float):
        self.balance = initial_balance
        self.positions: dict[str, PaperPosition] = {}
        self.closed_trades: list[dict] = []
        self._pos_counter = 0

    def buy(
        self,
        symbol: str,
        size_usd: float,
        price: float,
        stop_loss_price: Optional[float] = None,
        take_profit_price: Optional[float] = None,
        side: str = "LONG",
    ) -> str:
        if size_usd > self.balance:
            logger.warning(f"Paper: недостаточно баланса ({self.balance:.2f} < {size_usd:.2f})")
            size_usd = self.balance
        self._pos_counter += 1
        pos_id = f"{symbol}_{self._pos_counter}"
        self.balance -= size_usd
        pos = PaperPosition(
            id=pos_id,
            symbol=symbol,
            side=side,
            entry_price=price,
            size_usd=size_usd,
            stop_loss=stop_loss_price,
            take_profit=take_profit_price,
        )
        self.positions[pos_id] = pos
        logger.info(
            f"Paper BUY: {symbol} {side} | size={size_usd:.2f} USD | "
            f"entry={price:.4f} | sl={stop_loss_price} | tp={take_profit_price}"
        )
        return pos_id

    def close(self, pos_id: str, exit_price: float, reason: str = "manual") -> dict:
        if pos_id not in self.positions:
            logger.warning(f"Paper: позиция {pos_id} не найдена")
            return {}
        pos = self.positions.pop(pos_id)
        price_diff = exit_price - pos.entry_price
        if pos.side in ("SHORT", "NO"):
            price_diff = -price_diff
        pnl_pct = price_diff / pos.entry_price
        pnl_usd = pos.size_usd * pnl_pct
        self.balance += pos.size_usd + pnl_usd
        trade = {
            "pos_id": pos_id,
            "symbol": pos.symbol,
            "side": pos.side,
            "entry_price": pos.entry_price,
            "exit_price": exit_price,
            "size_usd": pos.size_usd,
            "pnl_usd": pnl_usd,
            "pnl_pct": pnl_pct,
            "reason": reason,
            "opened_at": pos.opened_at,
            "closed_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }
        self.closed_trades.append(trade)
        logger.info(
            f"Paper CLOSE: {pos.symbol} | exit={exit_price:.4f} | "
            f"pnl={pnl_usd:+.2f} USD ({pnl_pct:+.2%}) | reason={reason}"
        )
        return trade

    def check_stops(self, prices: dict[str, float]):
        """Проверить все позиции на stop-loss и take-profit."""
        for pos_id, pos in list(self.positions.items()):
            price = prices.get(pos.symbol)
            if price is None:
                continue
            if pos.stop_loss and price <= pos.stop_loss:
                self.close(pos_id, price, "stop_loss")
            elif pos.take_profit and price >= pos.take_profit:
                self.close(pos_id, price, "take_profit")

    def portfolio_value(self, prices: Optional[dict] = None) -> float:
        pos_val = 0.0
        for pos in self.positions.values():
            price = prices.get(pos.symbol, pos.entry_price) if prices else pos.entry_price
            diff = price - pos.entry_price
            if pos.side in ("SHORT", "NO"):
                diff = -diff
            pos_val += pos.size_usd * (1 + diff / pos.entry_price)
        return self.balance + pos_val

    def to_dict(self) -> dict:
        return {
            "balance": self.balance,
            "positions": {
                pid: {
                    "id": p.id,
                    "symbol": p.symbol,
                    "side": p.side,
                    "entry_price": p.entry_price,
                    "size_usd": p.size_usd,
                    "stop_loss": p.stop_loss,
                    "take_profit": p.take_profit,
                    "opened_at": p.opened_at,
                    "platform": p.platform,
                }
                for pid, p in self.positions.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict, initial_balance: float) -> "PaperTrader":
        trader = cls(data.get("balance", initial_balance))
        for pid, pd_ in data.get("positions", {}).items():
            trader.positions[pid] = PaperPosition(
                id=pd_["id"],
                symbol=pd_["symbol"],
                side=pd_["side"],
                entry_price=pd_["entry_price"],
                size_usd=pd_["size_usd"],
                stop_loss=pd_.get("stop_loss"),
                take_profit=pd_.get("take_profit"),
                opened_at=pd_.get("opened_at", ""),
                platform=pd_.get("platform", "paper"),
            )
        return trader
