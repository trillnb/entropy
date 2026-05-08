"""
Стратегия S5: Drawdown Accumulation (Phase 2).

Идея: высококачественные активы (BTC, TQQQ, ETH) временно падают на 15-40%
в течение медвежьих циклов. Это возможность набрать позицию DCA-методом
и держать до восстановления.

Отличие от Mean Reversion (S2):
  - S2 торгует краткосрочные oversold (1h, цель +8%)
  - S5 накапливает позицию при глубоких просадках (15-40%), цель +30-100%
  - S5 использует несколько уровней входа вместо одного
  - S5 ориентирован на недели/месяцы, не на часы
"""
from dataclasses import dataclass
from typing import Optional

import pandas as pd
from loguru import logger

from config import Config


@dataclass
class AccumulationSignal:
    action: str           # BUY | HOLD | CLOSE_ALL
    direction: str        # LONG | ""
    strength: float       # 0..1 — насколько агрессивно добавлять
    drawdown_from_peak: float   # текущая просадка от ATH/local_high
    level: int            # уровень DCA: 1, 2, 3 (каждый следующий крупнее)
    reason: str
    stop_loss_pct: float = 0.40   # широкий стоп — 40% (медвежий рынок)
    take_profit_pct: float = 0.50 # цель восстановления — +50%


# Уровни входа: при какой просадке от ATH добавляем позицию
DCA_LEVELS = [
    (0.15, 1, 0.4),   # -15% → уровень 1, размер 40% от макс позиции
    (0.25, 2, 0.7),   # -25% → уровень 2, размер 70%
    (0.40, 3, 1.0),   # -40% → уровень 3, размер 100% (максимальный вход)
]


def generate_signal(
    df: pd.DataFrame,
    peak_lookback: int = 500,
    current_level: int = 0,
) -> AccumulationSignal:
    """
    Логика:
    1. Находим локальный пик за последние peak_lookback свечей
    2. Считаем просадку от пика
    3. Проверяем уровни DCA — если попали на новый уровень → BUY
    4. Если RSI < 20 (капитуляция) — приоритетный вход
    5. Если цена вернулась к пику (-5% от него) → CLOSE_ALL

    Args:
        df: OHLCV + индикаторы
        peak_lookback: окно для поиска локального пика (в свечах)
        current_level: уже достигнутый уровень DCA (0 = нет позиций)
    """
    if df is None or len(df) < 50:
        return AccumulationSignal("HOLD", "", 0.0, 0.0, 0, "мало данных")

    last = df.iloc[-1]
    close = float(last["close"])
    rsi   = float(last.get("rsi", 50))
    vol   = float(last.get("volume", 1))
    vol_sma = float(last.get("volume_sma", 1))

    # Локальный ATH за окно
    lookback = min(peak_lookback, len(df))
    local_high = float(df["high"].tail(lookback).max())

    if local_high <= 0:
        return AccumulationSignal("HOLD", "", 0.0, 0.0, 0, "нет данных по пику")

    drawdown = (local_high - close) / local_high

    # Сигнал на закрытие: восстановление до -5% от пика
    if drawdown <= 0.05 and current_level > 0:
        reason = f"Восстановление до {drawdown:.1%} от пика — закрываем накопленную позицию"
        logger.info(f"DrawdownAccumulation CLOSE_ALL: {reason}")
        return AccumulationSignal("CLOSE_ALL", "", 1.0, drawdown, current_level, reason)

    # Проверяем DCA уровни — ищем следующий незадействованный
    target_level = 0
    target_size_mult = 0.0
    for dd_threshold, level, size_mult in DCA_LEVELS:
        if drawdown >= dd_threshold and level > current_level:
            target_level = level
            target_size_mult = size_mult

    if target_level == 0:
        reason = (
            f"Просадка {drawdown:.1%}: "
            + (f"ниже порога -15% (уровень 1)" if drawdown < 0.15 else f"уровень {current_level} уже достигнут")
        )
        return AccumulationSignal("HOLD", "", 0.0, drawdown, current_level, reason)

    # Подтверждения
    capitulation = rsi < 25        # RSI < 25 — признак паники/капитуляции
    high_volume   = vol > vol_sma * 1.5  # аномально высокий объём при падении

    strength = target_size_mult
    if capitulation:
        strength = min(1.0, strength + 0.2)   # агрессивнее при капитуляции
    if not high_volume and target_level == 1:
        strength *= 0.6  # консервативнее если нет объёма при первом входе

    # Стоп и тейк зависят от уровня
    sl_pct = 0.25 + target_level * 0.05   # 30%, 35%, 40% — шире с каждым уровнем
    tp_pct = 0.30 + target_level * 0.10   # 40%, 50%, 60% — выше с каждым уровнем

    reason = (
        f"DCA уровень {target_level}: просадка {drawdown:.1%} от пика={local_high:.0f}. "
        f"RSI={rsi:.1f} капитуляция={capitulation} объём×={vol/vol_sma:.1f}x"
    )
    logger.info(f"DrawdownAccumulation BUY L{target_level}: {reason}")
    return AccumulationSignal("BUY", "LONG", strength, drawdown, target_level, reason, sl_pct, tp_pct)


def should_add_to_position(
    df: pd.DataFrame,
    current_level: int,
    peak_lookback: int = 500,
) -> bool:
    """Быстрая проверка — нужно ли добавлять к позиции."""
    sig = generate_signal(df, peak_lookback, current_level)
    return sig.action == "BUY"
