"""
Стратегия S1: Trend Following (EMA 50/200 + RSI + объём).
Работает на крипто-рынках (Bybit/MEXC).
"""
from dataclasses import dataclass
from typing import Optional

import pandas as pd
from loguru import logger

from config import Config


@dataclass
class TrendSignal:
    action: str           # BUY | SELL | HOLD
    direction: str        # LONG | SHORT | ""
    strength: float       # 0..1
    reason: str
    stop_loss_pct: float = Config.STOP_LOSS_DEFAULT_PCT
    take_profit_pct: float = Config.TAKE_PROFIT_DEFAULT_PCT


def generate_signal(df: pd.DataFrame) -> TrendSignal:
    """
    Логика:
    - BUY LONG:  EMA50 > EMA200 (golden cross зоне) + RSI 45–65 + объём выше SMA
    - SELL SHORT: EMA50 < EMA200 (death cross зоне) + RSI 35–55 + объём выше SMA
    - HOLD: всё остальное
    """
    if df is None or len(df) < 210:
        return TrendSignal("HOLD", "", 0.0, "недостаточно данных")

    last = df.iloc[-1]
    prev = df.iloc[-2]

    close    = float(last["close"])
    ema50    = float(last.get("ema50", close))
    ema200   = float(last.get("ema200", close))
    rsi      = float(last.get("rsi", 50))
    vol      = float(last.get("volume", 1))
    vol_sma  = float(last.get("volume_sma", 1))
    macd_diff = float(last.get("macd_diff", 0))
    prev_macd = float(prev.get("macd_diff", 0))

    vol_ok = vol > vol_sma * 0.8

    # Тренд
    bull_trend = ema50 > ema200
    bear_trend = ema50 < ema200

    # EMA-кросс (свежий)
    prev_ema50  = float(prev.get("ema50", ema50))
    prev_ema200 = float(prev.get("ema200", ema200))
    golden_cross = prev_ema50 <= prev_ema200 and ema50 > ema200
    death_cross  = prev_ema50 >= prev_ema200 and ema50 < ema200

    # MACD подтверждение
    macd_bull = macd_diff > 0 and macd_diff > prev_macd
    macd_bear = macd_diff < 0 and macd_diff < prev_macd

    # Сила сигнала
    strength = 0.0

    # BUY сигнал
    if bull_trend and 40 <= rsi <= 68 and vol_ok:
        strength = 0.5
        if golden_cross:
            strength += 0.3
        if macd_bull:
            strength += 0.2
        if rsi < 55:
            strength += 0.1
        strength = min(1.0, strength)
        sl = Config.STOP_LOSS_DEFAULT_PCT
        tp = max(Config.TAKE_PROFIT_DEFAULT_PCT, sl * 3)
        reason = (
            f"Тренд↑ EMA50>{ema50:.0f}>EMA200={ema200:.0f} "
            f"RSI={rsi:.1f} vol_ok={vol_ok} cross={golden_cross}"
        )
        logger.debug(f"TrendFollowing BUY: strength={strength:.2f} {reason}")
        return TrendSignal("BUY", "LONG", strength, reason, sl, tp)

    # SELL сигнал
    if bear_trend and 32 <= rsi <= 60 and vol_ok:
        strength = 0.5
        if death_cross:
            strength += 0.3
        if macd_bear:
            strength += 0.2
        if rsi > 45:
            strength += 0.1
        strength = min(1.0, strength)
        sl = Config.STOP_LOSS_DEFAULT_PCT
        tp = max(Config.TAKE_PROFIT_DEFAULT_PCT, sl * 3)
        reason = (
            f"Тренд↓ EMA50={ema50:.0f}<EMA200={ema200:.0f} "
            f"RSI={rsi:.1f} vol_ok={vol_ok} cross={death_cross}"
        )
        logger.debug(f"TrendFollowing SELL: strength={strength:.2f} {reason}")
        return TrendSignal("SELL", "SHORT", strength, reason, sl, tp)

    return TrendSignal("HOLD", "", 0.0, f"нет тренда (EMA50/200 разница {abs(ema50-ema200)/ema200:.1%})")
