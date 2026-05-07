"""Stochastic Engine: GBMPriceModel — геометрическое броуновское движение."""
import math

import numpy as np
import pandas as pd
from loguru import logger


class GBMPriceModel:
    """
    Модель: S_T = S_0 * exp((μ - σ²/2)*T + σ*√T*Z)
    где Z ~ N(0,1).

    P(S_T > K) вычисляется аналитически через нормальное распределение.
    μ и σ автоматически калибруются из исторических данных.
    """

    def __init__(self, mu: float = 0.0, sigma: float = 0.02):
        self.mu = mu        # drift (в единицах периода)
        self.sigma = sigma  # волатильность (в единицах периода)
        self._calibrated = False

    def calibrate(self, df: pd.DataFrame, timeframe_hours: int = 1) -> "GBMPriceModel":
        """Автокалибровка из OHLCV. Период = timeframe_hours часов."""
        if df is None or len(df) < 30:
            logger.warning("GBM: мало данных для калибровки, используем defaults")
            return self

        log_returns = np.log(df["close"] / df["close"].shift(1)).dropna()
        self.mu = float(log_returns.mean())
        self.sigma = float(log_returns.std())
        self._calibrated = True
        logger.debug(f"GBM калиброван: μ={self.mu:.6f} σ={self.sigma:.6f}")
        return self

    def prob_above(self, s0: float, k: float, t_periods: int) -> float:
        """
        P(S_T > K) аналитически.
        t_periods: количество периодов до горизонта.
        """
        if self.sigma <= 0 or t_periods <= 0 or s0 <= 0:
            return 0.5

        t = float(t_periods)
        drift_term = (self.mu - 0.5 * self.sigma ** 2) * t
        vol_term = self.sigma * math.sqrt(t)

        if vol_term == 0:
            return 1.0 if s0 * math.exp(drift_term) > k else 0.0

        # P(S_T > K) = Φ(d) где d = (ln(S0/K) + (μ - σ²/2)*T) / (σ*√T)
        d = (math.log(s0 / k) + drift_term) / vol_term
        return float(_norm_cdf(d))

    def expected_return(self, t_periods: int) -> float:
        """E[S_T/S_0] = exp(μ*T)."""
        return math.exp(self.mu * t_periods)


def _norm_cdf(x: float) -> float:
    """Φ(x) через math.erfc."""
    return 0.5 * math.erfc(-x / math.sqrt(2))
