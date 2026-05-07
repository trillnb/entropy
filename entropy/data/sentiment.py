"""Data Layer: Fear & Greed Index и сентимент."""
import aiohttp
from loguru import logger

TIMEOUT = aiohttp.ClientTimeout(total=3)


async def fetch_fear_and_greed() -> dict:
    url = "https://api.alternative.me/fng/?limit=1"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=TIMEOUT) as r:
                data = await r.json()
                item = data["data"][0]
                result = {
                    "value": int(item["value"]),
                    "classification": item["value_classification"],
                    "timestamp": item["timestamp"],
                }
                logger.debug(f"Fear&Greed: {result['value']} ({result['classification']})")
                return result
    except Exception as e:
        logger.warning(f"Fear&Greed error: {e} — возвращаем нейтральный")
        return {"value": 50, "classification": "Neutral", "timestamp": "0"}


def interpret_fear_greed(value: int) -> str:
    if value <= 20:
        return "extreme_fear"
    if value <= 40:
        return "fear"
    if value <= 60:
        return "neutral"
    if value <= 80:
        return "greed"
    return "extreme_greed"
