"""Brain Layer: ML Screener — слой 1 (быстрый фильтр)."""
import pandas as pd
from loguru import logger


def score_candidate(df: pd.DataFrame) -> dict:
    """
    Быстрая оценка кандидата по техническим индикаторам.
    Возвращает score 0-10 и сигнал.
    Работает без Claude — только математика.
    """
    if df is None or len(df) < 50:
        return {"score": 0, "signal": "NEUTRAL", "reason": "insufficient data"}

    last = df.iloc[-1]
    score = 5.0

    rsi = last.get("rsi", 50)
    if rsi < 30:
        score += 2
    elif rsi < 40:
        score += 1
    elif rsi > 70:
        score -= 2
    elif rsi > 60:
        score -= 1

    macd_diff = last.get("macd_diff", 0)
    if macd_diff > 0:
        score += 1
    else:
        score -= 1

    close = last["close"]
    bb_upper = last.get("bb_upper", close * 1.02)
    bb_lower = last.get("bb_lower", close * 0.98)
    if close < bb_lower:
        score += 1.5
    elif close > bb_upper:
        score -= 1.5

    ema50 = last.get("ema50", close)
    ema200 = last.get("ema200", close)
    if ema50 > ema200:
        score += 0.5
    else:
        score -= 0.5

    vol = last.get("volume", 1)
    vol_sma = last.get("volume_sma", 1)
    if vol_sma and vol > vol_sma * 1.5:
        score += 1

    score = max(0, min(10, score))

    if score >= 7:
        signal = "STRONG_BUY"
    elif score >= 6:
        signal = "BUY"
    elif score <= 3:
        signal = "STRONG_SELL"
    elif score <= 4:
        signal = "SELL"
    else:
        signal = "NEUTRAL"

    logger.debug(f"Screener: score={score:.1f} signal={signal}")
    return {"score": score, "signal": signal}


def filter_candidates(candidates: list[dict], top_n: int = 10) -> list[dict]:
    """Оставить топ-N кандидатов для передачи в Claude."""
    filtered = [c for c in candidates if c.get("signal") not in ("NEUTRAL",)]
    sorted_candidates = sorted(filtered, key=lambda x: abs(x["score"] - 5), reverse=True)
    return sorted_candidates[:top_n]
