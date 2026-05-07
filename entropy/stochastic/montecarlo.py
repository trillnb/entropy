"""Stochastic Engine: MonteCarloEstimator — доверительный интервал вероятности."""
from typing import Optional

import numpy as np
from loguru import logger


class MonteCarloEstimator:
    """
    Оценивает 90% доверительный интервал для вероятности исхода
    через симуляцию портфелей ставок.
    """

    def __init__(self, n_simulations: int = 5000, random_seed: Optional[int] = None):
        self.n = n_simulations
        self._rng = np.random.default_rng(random_seed)

    def estimate_ci(
        self,
        prob: float,
        n_trials: int = 100,
        confidence: float = 0.90,
    ) -> tuple[float, float]:
        """
        Возвращает (lower, upper) CI для вероятности `prob`
        на основе `n_trials` экспериментов.
        """
        alpha = 1 - confidence
        outcomes = self._rng.binomial(1, prob, size=(self.n, n_trials))
        win_rates = outcomes.mean(axis=1)
        lower = float(np.percentile(win_rates, alpha / 2 * 100))
        upper = float(np.percentile(win_rates, (1 - alpha / 2) * 100))
        return lower, upper

    def simulate_pnl(
        self,
        prob: float,
        edge: float,
        bet_size: float,
        n_bets: int = 50,
    ) -> dict:
        """
        Симулирует P&L для `n_bets` ставок с заданным edge.
        Возвращает статистику по симуляциям.
        """
        win_pnl = bet_size * (1 + edge)
        loss_pnl = -bet_size

        wins = self._rng.binomial(1, prob, size=(self.n, n_bets))
        pnl_matrix = np.where(wins, win_pnl, loss_pnl)
        total_pnl = pnl_matrix.sum(axis=1)

        return {
            "mean_pnl": float(total_pnl.mean()),
            "median_pnl": float(np.median(total_pnl)),
            "pnl_5pct": float(np.percentile(total_pnl, 5)),
            "pnl_95pct": float(np.percentile(total_pnl, 95)),
            "prob_positive": float((total_pnl > 0).mean()),
            "max_drawdown_mean": float(
                np.array([self._max_dd(pnl_matrix[i]) for i in range(min(500, self.n))]).mean()
            ),
        }

    @staticmethod
    def _max_dd(pnl_series: np.ndarray) -> float:
        cum = np.cumsum(pnl_series)
        peak = np.maximum.accumulate(cum)
        dd = peak - cum
        return float(dd.max()) if len(dd) else 0.0

    def is_uncertain(self, prob: float, threshold: float = 0.25) -> bool:
        """Возвращает True если CI слишком широкий — лучше HOLD."""
        lo, hi = self.estimate_ci(prob)
        return (hi - lo) > threshold


