"""Data Layer: on-chain данные (Phase 3 stub)."""
from loguru import logger


async def fetch_polymarket_markets() -> list[dict]:
    """Получить список открытых рынков Polymarket."""
    try:
        import aiohttp
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://clob.polymarket.com/markets",
                timeout=aiohttp.ClientTimeout(total=5),
            ) as r:
                data = await r.json()
                markets = data if isinstance(data, list) else data.get("data", [])
                logger.info(f"Polymarket: {len(markets)} рынков")
                return markets
    except Exception as e:
        logger.warning(f"Polymarket markets error: {e}")
        return []


async def fetch_top_wallet_activity(wallet_addresses: list[str]) -> list[dict]:
    """Phase 3: мониторинг топ-трейдеров on-chain (заглушка)."""
    logger.debug("fetch_top_wallet_activity: Phase 3 stub")
    return []
