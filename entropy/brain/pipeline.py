"""Brain Layer: основной pipeline принятия решений."""
import asyncio
from datetime import datetime, timezone
from typing import Optional

from loguru import logger

from config import Config
from entropy.brain import claude_agent, screener


async def run_decision_pipeline(
    market_data: dict,
    news: list[dict],
    sentiment: dict,
    edge_analysis: Optional[dict] = None,
) -> dict:
    """
    Полный pipeline: Screener → фильтр → Claude.
    Возвращает финальное решение.
    """
    df = market_data.get("ohlcv")

    screen = screener.score_candidate(df) if df is not None else {"score": 5, "signal": "NEUTRAL"}
    market_data["screener_score"] = screen["score"]
    market_data["screener_signal"] = screen["signal"]

    if screen["signal"] == "NEUTRAL":
        logger.info(f"Screener: NEUTRAL — пропускаем Claude")
        return _hold_with_reason("screener neutral")

    logger.info(f"Screener пропустил кандидата: score={screen['score']:.1f} signal={screen['signal']}")

    decision = await claude_agent.analyze(market_data, news, sentiment)

    decision["screener_score"] = screen["score"]
    decision["screener_signal"] = screen["signal"]
    decision["decided_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()

    if edge_analysis:
        decision["kl_divergence"] = edge_analysis.get("kl_divergence", 0)
        decision["edge_score"] = edge_analysis.get("score", 0)
        decision["edge"] = edge_analysis.get("edge", 0)

    return decision


def _hold_with_reason(reason: str) -> dict:
    return {
        "action": "HOLD",
        "direction": None,
        "confidence": 0.0,
        "our_probability": 0.5,
        "reasoning": reason,
        "risk_level": "HIGH",
        "sl_pct": Config.STOP_LOSS_DEFAULT_PCT,
        "tp_pct": Config.TAKE_PROFIT_DEFAULT_PCT,
        "decided_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }
