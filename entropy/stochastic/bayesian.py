"""Stochastic Engine: BayesianUpdater — обновление вероятности по теореме Байеса."""
from dataclasses import dataclass
from typing import Optional

from loguru import logger


@dataclass
class NewsSignal:
    """Сигнал от одной новости."""
    title: str
    sentiment: float        # -1.0 (очень негативно) .. +1.0 (очень позитивно)
    relevance: float = 1.0  # 0..1


class BayesianUpdater:
    """
    P(H|E) = P(E|H) * P(H) / P(E)

    H = "событие произойдёт"
    E = новость с сентиментом
    """

    def __init__(self, prior: float = 0.5):
        if not 0 < prior < 1:
            raise ValueError(f"Prior must be in (0, 1), got {prior}")
        self.prior = prior
        self.posterior = prior
        self._updates: list[dict] = []

    def update(self, signal: NewsSignal) -> float:
        """Обновить posterior одним сигналом."""
        # P(E|H) и P(E|¬H) зависят от сентимента
        # Позитивная новость → повышает P(E|H), понижает P(E|¬H)
        base_likelihood_ratio = 1.0 + signal.sentiment * signal.relevance * 0.5
        # Ограничиваем: не менее 0.2 и не более 5.0
        lr = max(0.2, min(5.0, base_likelihood_ratio))

        p_h = self.posterior
        p_not_h = 1 - p_h

        # Байесовское обновление через likelihood ratio
        p_h_new = (lr * p_h) / (lr * p_h + p_not_h)
        p_h_new = max(0.02, min(0.98, p_h_new))  # не даём уйти в 0 или 1

        self._updates.append({
            "signal": signal.title[:60],
            "sentiment": signal.sentiment,
            "lr": lr,
            "before": self.posterior,
            "after": p_h_new,
        })
        self.posterior = p_h_new
        return self.posterior

    def update_batch(self, signals: list[NewsSignal]) -> float:
        for s in signals:
            self.update(s)
        logger.debug(
            f"Bayesian: prior={self.prior:.3f} → posterior={self.posterior:.3f} "
            f"({len(signals)} сигналов)"
        )
        return self.posterior

    def reset(self, prior: Optional[float] = None):
        self.prior = prior or self.prior
        self.posterior = self.prior
        self._updates.clear()

    @staticmethod
    def sentiment_from_keywords(title: str) -> float:
        """Простой keyword-сентимент для news pipeline."""
        title_l = title.lower()
        positive = ["surge", "rally", "bull", "record", "breakthrough", "win",
                    "approval", "yes", "pass", "beat", "above", "high", "growth"]
        negative = ["crash", "drop", "fall", "bear", "fail", "reject", "ban",
                    "no", "below", "loss", "risk", "fear", "dump", "hack"]
        pos = sum(1 for w in positive if w in title_l)
        neg = sum(1 for w in negative if w in title_l)
        total = pos + neg
        if total == 0:
            return 0.0
        return (pos - neg) / total
