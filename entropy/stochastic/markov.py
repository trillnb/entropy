"""Stochastic Engine: MarkovRegimeDetector — определение режима рынка."""
from enum import Enum
from typing import Optional

import numpy as np
import pandas as pd
from loguru import logger


class MarketRegime(str, Enum):
    BULL    = "BULL"
    BEAR    = "BEAR"
    SIDEWAYS = "SIDEWAYS"
    PANIC   = "PANIC"


# Матрица переходов 4×4 (строки = текущий режим, столбцы = следующий)
# [BULL, BEAR, SIDEWAYS, PANIC]
# Получена эмпирически из крипто-данных 2018-2024
DEFAULT_TRANSITION_MATRIX = np.array([
    [0.70, 0.10, 0.15, 0.05],   # из BULL
    [0.15, 0.60, 0.15, 0.10],   # из BEAR
    [0.25, 0.20, 0.50, 0.05],   # из SIDEWAYS
    [0.20, 0.40, 0.15, 0.25],   # из PANIC
])

REGIMES = [MarketRegime.BULL, MarketRegime.BEAR, MarketRegime.SIDEWAYS, MarketRegime.PANIC]
REGIME_IDX = {r: i for i, r in enumerate(REGIMES)}


class MarkovRegimeDetector:
    def __init__(self, transition_matrix: Optional[np.ndarray] = None):
        self.T = transition_matrix if transition_matrix is not None else DEFAULT_TRANSITION_MATRIX
        self._validate_matrix()

    def _validate_matrix(self):
        assert self.T.shape == (4, 4), "Матрица должна быть 4×4"
        assert np.allclose(self.T.sum(axis=1), 1.0, atol=0.01), "Строки должны суммироваться в 1"

    def detect(self, df: pd.DataFrame) -> MarketRegime:
        """
        Определяет текущий режим по последним свечам.
        Использует: RSI, ATR, процентное изменение цены, EMA-кросс.
        """
        if df is None or len(df) < 20:
            return MarketRegime.SIDEWAYS

        last = df.iloc[-1]
        rsi = float(last.get("rsi", 50))
        close = float(last["close"])
        ema50 = float(last.get("ema50", close))
        ema200 = float(last.get("ema200", close))
        atr = float(last.get("atr", 0))

        # Нормализованная волатильность
        vol_norm = atr / close if close > 0 else 0

        # 20-свечное изменение цены
        if len(df) >= 20:
            price_20 = float(df["close"].iloc[-20])
            change_20 = (close - price_20) / price_20
        else:
            change_20 = 0.0

        # PANIC: высокая волатильность + резкое падение
        if vol_norm > 0.04 and change_20 < -0.15:
            return MarketRegime.PANIC

        # BULL: восходящий тренд
        if rsi > 55 and ema50 > ema200 and change_20 > 0.05:
            return MarketRegime.BULL

        # BEAR: нисходящий тренд
        if rsi < 45 and ema50 < ema200 and change_20 < -0.05:
            return MarketRegime.BEAR

        return MarketRegime.SIDEWAYS

    def predict_next(self, current: MarketRegime, steps: int = 1) -> dict[MarketRegime, float]:
        """Вероятность каждого режима через N шагов."""
        state = np.zeros(4)
        state[REGIME_IDX[current]] = 1.0
        T_n = np.linalg.matrix_power(self.T, steps)
        probs = state @ T_n
        return {r: float(probs[i]) for i, r in enumerate(REGIMES)}

    def strategy_params(self, regime: MarketRegime) -> dict:
        """Параметры стратегии для текущего режима."""
        params = {
            MarketRegime.BULL: {
                "kelly_multiplier": 1.0,
                "min_edge_override": None,
                "allow_long": True,
                "allow_short": False,
            },
            MarketRegime.BEAR: {
                "kelly_multiplier": 0.75,
                "min_edge_override": None,
                "allow_long": False,
                "allow_short": True,
            },
            MarketRegime.SIDEWAYS: {
                "kelly_multiplier": 0.5,
                "min_edge_override": 0.10,  # требуем больший edge
                "allow_long": True,
                "allow_short": True,
            },
            MarketRegime.PANIC: {
                "kelly_multiplier": 0.25,
                "min_edge_override": 0.15,  # только очень сильный edge
                "allow_long": False,
                "allow_short": True,
            },
        }
        return params[regime]
