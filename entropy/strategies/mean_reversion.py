"""Стратегия S2: Mean Reversion (RSI extremes + Bollinger Bands)."""
from dataclasses import dataclass

import pandas as pd
from loguru import logger

from config import Config


@dataclass
class ReversionSignal:
    action: str
    direction: str
    strength: float
    reason: str
    stop_loss_pct: float = Config.STOP_LOSS_DEFAULT_PCT
    take_profit_pct: float = 0.08  # цель возврата к середине


def generate_signal(df: pd.DataFrame) -> ReversionSignal:
    """
    BUY: RSI < 30 + цена ниже BB_lower + объём выше среднего
    SELL: RSI > 70 + цена выше BB_upper
    """
    if df is None or len(df) < 30:
        return ReversionSignal("HOLD", "", 0.0, "мало данных")

    last = df.iloc[-1]
    close   = float(last["close"])
    rsi     = float(last.get("rsi", 50))
    bb_up   = float(last.get("bb_upper", close * 1.02))
    bb_lo   = float(last.get("bb_lower", close * 0.98))
    vol     = float(last.get("volume", 1))
    vol_sma = float(last.get("volume_sma", 1))

    vol_ok = vol > vol_sma * 0.9

    if rsi < 30 and close < bb_lo and vol_ok:
        strength = min(1.0, (30 - rsi) / 20 + (bb_lo - close) / close * 10)
        reason = f"Oversold: RSI={rsi:.1f} ниже BB_lower={bb_lo:.0f}"
        logger.debug(f"MeanReversion BUY: {reason}")
        return ReversionSignal("BUY", "LONG", strength, reason)

    if rsi > 70 and close > bb_up and vol_ok:
        strength = min(1.0, (rsi - 70) / 20 + (close - bb_up) / close * 10)
        reason = f"Overbought: RSI={rsi:.1f} выше BB_upper={bb_up:.0f}"
        logger.debug(f"MeanReversion SELL: {reason}")
        return ReversionSignal("SELL", "SHORT", strength, reason)

    return ReversionSignal("HOLD", "", 0.0, f"RSI={rsi:.1f} в норме")
