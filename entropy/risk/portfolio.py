"""Portfolio-уровень: агрегирование позиций."""
from typing import Optional
from loguru import logger


class EntropyPortfolioManager:
    def __init__(self, initial_balance: float):
        self.cash = initial_balance
        self.positions: dict[str, dict] = {}

    def total_value(self, prices: Optional[dict] = None) -> float:
        pos_value = sum(
            p["size"] * (prices.get(pid, p["entry_price"]) if prices else p["entry_price"])
            for pid, p in self.positions.items()
        )
        return self.cash + pos_value

    def correlation_ok(self, new_symbol: str, max_corr: float = 0.7) -> bool:
        """Phase 1: простая проверка — не дублировать один актив."""
        for pos_id in self.positions:
            if new_symbol in pos_id:
                logger.warning(f"Корреляционный фильтр: {new_symbol} уже в портфеле")
                return False
        return True

    def to_dict(self) -> dict:
        return {"cash": self.cash, "positions": self.positions}

    def update_from_dict(self, data: dict):
        self.cash = data.get("cash", self.cash)
        self.positions = data.get("positions", {})
