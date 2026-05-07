"""Brain Layer: Claude Analyst — слой 2."""
import asyncio
import json
from typing import Any

import anthropic
from loguru import logger

from config import Config
from entropy.brain.prompts import SYSTEM_ANALYST, USER_ANALYST_TEMPLATE

_client: anthropic.AsyncAnthropic | None = None


def _get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=Config.ANTHROPIC_API_KEY)
    return _client


def _build_user_prompt(market_data: dict, news: list[dict], sentiment: dict) -> str:
    df = market_data.get("ohlcv")
    last = df.iloc[-1] if df is not None and len(df) > 0 else {}

    rsi = float(last.get("rsi", 50))
    macd_diff = float(last.get("macd_diff", 0))
    close = float(last.get("close", 0))
    bb_upper = float(last.get("bb_upper", close * 1.02))
    bb_lower = float(last.get("bb_lower", close * 0.98))
    bb_mid = float(last.get("bb_mid", close))
    bb_position = (
        "above_upper" if close > bb_upper else
        "below_lower" if close < bb_lower else
        f"{(close - bb_lower) / (bb_upper - bb_lower):.0%} внутри канала"
    )
    ema50 = float(last.get("ema50", close))
    ema200 = float(last.get("ema200", close))
    ema_cross = "БЫЧЬЕ пересечение (EMA50 > EMA200)" if ema50 > ema200 else "МЕДВЕЖЬЕ (EMA50 < EMA200)"
    vol = float(last.get("volume", 1))
    vol_sma = float(last.get("volume_sma", 1))
    volume_ratio = vol / vol_sma if vol_sma else 1.0
    atr = float(last.get("atr", 0))

    news_summary = "\n".join(
        f"- {n.get('title', '')}" for n in news[:3]
    ) or "- нет данных"

    market_price = market_data.get("market_price", 0.5)

    return USER_ANALYST_TEMPLATE.format(
        market_description=market_data.get("description", market_data.get("symbol", "UNKNOWN")),
        platform=market_data.get("platform", "crypto"),
        rsi=rsi,
        macd_diff=macd_diff,
        bb_position=bb_position,
        ema_cross=ema_cross,
        volume_ratio=volume_ratio,
        atr=atr,
        news_summary=news_summary,
        fear_greed_value=sentiment.get("value", 50),
        fear_greed_label=sentiment.get("classification", "Neutral"),
        bayesian_prob=market_data.get("bayesian_prob", 0.5),
        regime=market_data.get("regime", "UNKNOWN"),
        market_price=market_price,
        market_price_raw=f"{market_price:.4f}",
    )


async def analyze(market_data: dict, news: list[dict], sentiment: dict) -> dict:
    """
    Вызывает Claude для анализа рынка.
    При любой ошибке возвращает HOLD.
    """
    if not Config.ANTHROPIC_API_KEY:
        logger.warning("ANTHROPIC_API_KEY не задан — mock HOLD")
        return _mock_decision()

    user_prompt = _build_user_prompt(market_data, news, sentiment)
    client = _get_client()

    try:
        response = await asyncio.wait_for(
            client.messages.create(
                model=Config.CLAUDE_MODEL_ANALYST,
                max_tokens=Config.CLAUDE_MAX_TOKENS,
                system=[
                    {
                        "type": "text",
                        "text": SYSTEM_ANALYST,
                        "cache_control": {"type": "ephemeral"},  # prompt caching
                    }
                ],
                messages=[{"role": "user", "content": user_prompt}],
            ),
            timeout=Config.CLAUDE_TIMEOUT_SEC,
        )
        raw = response.content[0].text.strip()
        logger.debug(f"Claude raw response: {raw[:200]}")
        decision = json.loads(raw)
        decision["model"] = Config.CLAUDE_MODEL_ANALYST
        decision["input_tokens"] = response.usage.input_tokens
        decision["output_tokens"] = response.usage.output_tokens
        logger.info(
            f"Claude: action={decision.get('action')} "
            f"confidence={decision.get('confidence', 0):.2f} "
            f"tokens={response.usage.input_tokens}+{response.usage.output_tokens}"
        )
        return decision
    except json.JSONDecodeError as e:
        logger.error(f"Claude JSON parse error: {e} — HOLD")
        return _hold_decision(f"JSON parse error: {e}")
    except asyncio.TimeoutError:
        logger.error("Claude timeout — HOLD")
        return _hold_decision("timeout")
    except Exception as e:
        logger.error(f"Claude API error: {e} — HOLD")
        return _hold_decision(str(e))


def _hold_decision(reason: str) -> dict:
    return {
        "action": "HOLD",
        "direction": None,
        "confidence": 0.0,
        "our_probability": 0.5,
        "reasoning": f"Автоматический HOLD: {reason}",
        "risk_level": "HIGH",
        "sl_pct": 0.05,
        "tp_pct": 0.15,
    }


def _mock_decision() -> dict:
    return {
        "action": "HOLD",
        "direction": None,
        "confidence": 0.0,
        "our_probability": 0.5,
        "reasoning": "Mock режим: ANTHROPIC_API_KEY не задан",
        "risk_level": "HIGH",
        "sl_pct": 0.05,
        "tp_pct": 0.15,
        "model": "mock",
    }
