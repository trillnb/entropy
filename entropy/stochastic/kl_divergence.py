"""Stochastic Engine: InformationEdgeAnalyzer — KL-дивергенция и edge-рейтинг."""
import math

from loguru import logger


class InformationEdgeAnalyzer:
    """
    KL(P || Q) = P*log(P/Q) + (1-P)*log((1-P)/(1-Q))
    где P = наша оценка вероятности, Q = рыночная цена.

    KL > 0 всегда когда P ≠ Q.
    KL > 0.05 → значимый информационный edge.
    """

    def kl_divergence(self, our_prob: float, market_prob: float) -> float:
        """KL-дивергенция Бернулли."""
        p = max(0.01, min(0.99, our_prob))
        q = max(0.01, min(0.99, market_prob))
        try:
            kl = p * math.log(p / q) + (1 - p) * math.log((1 - p) / (1 - q))
            return max(0.0, kl)
        except (ValueError, ZeroDivisionError):
            return 0.0

    def expected_value(self, our_prob: float, market_prob: float, payout: float = 1.0) -> float:
        """
        EV = our_prob * (1/market_prob - 1) - (1 - our_prob)
        При market_prob = цена ставки в диапазоне (0, 1).
        """
        if market_prob <= 0:
            return 0.0
        odds = (1 / market_prob) - 1
        return our_prob * odds - (1 - our_prob)

    def edge(self, our_prob: float, market_prob: float) -> float:
        """Простой edge: разность вероятностей."""
        return our_prob - market_prob

    def score_10(self, our_prob: float, market_prob: float) -> float:
        """
        Рейтинг edge 0–10:
        - Учитывает KL и absolute edge
        - 0 = нет edge, 10 = максимальный
        """
        kl = self.kl_divergence(our_prob, market_prob)
        abs_edge = abs(self.edge(our_prob, market_prob))
        ev = self.expected_value(our_prob, market_prob)

        # Нормализуем компоненты
        kl_score   = min(10, kl / 0.3 * 10)       # KL=0.3 → 10 баллов
        edge_score = min(10, abs_edge / 0.3 * 10)  # edge=30% → 10 баллов
        ev_score   = min(10, max(0, ev / 0.5 * 10))  # EV=0.5 → 10 баллов

        # Взвешенная сумма: EV важнее всего
        combined = 0.4 * ev_score + 0.35 * kl_score + 0.25 * edge_score
        return round(min(10, max(0, combined)), 2)

    def analyze(self, our_prob: float, market_prob: float) -> dict:
        kl = self.kl_divergence(our_prob, market_prob)
        e  = self.edge(our_prob, market_prob)
        ev = self.expected_value(our_prob, market_prob)
        sc = self.score_10(our_prob, market_prob)

        direction = "BUY" if e > 0 else ("SELL" if e < 0 else "HOLD")

        logger.debug(
            f"Edge analysis: our={our_prob:.3f} mkt={market_prob:.3f} "
            f"KL={kl:.4f} edge={e:+.3f} EV={ev:+.3f} score={sc:.1f}/10"
        )
        return {
            "our_prob": our_prob,
            "market_prob": market_prob,
            "kl_divergence": kl,
            "edge": e,
            "expected_value": ev,
            "score_10": sc,
            "direction": direction,
        }
