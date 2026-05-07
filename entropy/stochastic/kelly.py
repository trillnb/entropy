"""Stochastic Engine: KellyCriterion — оптимальный размер ставки."""
from dataclasses import dataclass

from config import Config


@dataclass
class KellyResult:
    full_kelly: float
    fractional_kelly: float
    kelly_with_costs: float
    recommended: float


class KellyCriterion:
    """
    Simple Kelly:   f = (p * b - q) / b
    где b = odds (во сколько раз умножается ставка при победе),
    p = вероятность победы, q = 1 - p.

    Fractional Kelly: fraction × full_kelly (по умолчанию 0.25).
    Kelly with costs: учитывает комиссию и проскальзывание.
    Multi-asset: нормализует Kelly по нескольким позициям.
    """

    def __init__(self, kelly_fraction: float = Config.KELLY_FRACTION):
        self.fraction = kelly_fraction

    def calculate(
        self,
        win_prob: float,
        win_odds: float,         # напр. 2.0 = выплата 1:1 (ставка×2 при победе)
        commission: float = 0.001,
        slippage: float = 0.001,
    ) -> KellyResult:
        if not (0 < win_prob < 1) or win_odds <= 0:
            return KellyResult(0, 0, 0, 0)

        loss_prob = 1 - win_prob
        net_odds = win_odds - 1  # чистая прибыль при победе

        full = (win_prob * net_odds - loss_prob) / net_odds
        full = max(0.0, full)

        fractional = full * self.fraction

        # Учёт издержек: уменьшаем effective edge
        cost = commission + slippage
        edge_after_cost = (win_prob * net_odds - loss_prob) / net_odds - cost / net_odds
        kelly_costs = max(0.0, edge_after_cost * self.fraction)

        recommended = min(fractional, kelly_costs)

        return KellyResult(
            full_kelly=round(full, 4),
            fractional_kelly=round(fractional, 4),
            kelly_with_costs=round(kelly_costs, 4),
            recommended=round(recommended, 4),
        )

    def position_size_usd(
        self,
        balance: float,
        win_prob: float,
        win_odds: float,
        commission: float = 0.001,
        slippage: float = 0.001,
    ) -> float:
        result = self.calculate(win_prob, win_odds, commission, slippage)
        size = balance * result.recommended
        # Hard cap: не более MAX_POSITION_PCT
        return min(size, balance * Config.MAX_POSITION_PCT)

    @staticmethod
    def normalize_multi_asset(kelly_fractions: list[float]) -> list[float]:
        """
        Если сумма Kelly > 1, нормализуем пропорционально.
        Защита от overfitting при множестве одновременных ставок.
        """
        total = sum(kelly_fractions)
        if total <= 1.0:
            return kelly_fractions
        return [f / total for f in kelly_fractions]

    @staticmethod
    def odds_from_edge(market_price: float, our_prob: float) -> float:
        """
        Перевести edge в odds для prediction markets.
        Если наша оценка 70%, рыночная цена 55% →
        odds = our_prob / market_price (нормализованная)
        """
        if market_price <= 0:
            return 1.0
        return our_prob / market_price
