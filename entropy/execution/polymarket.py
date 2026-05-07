"""Execution Layer: Polymarket CLOB API (Phase 1 stub)."""
from loguru import logger

from config import Config


class PolymarketClient:
    """Обёртка над py_clob_client."""

    def __init__(self):
        self._client = None

    def _ensure_client(self):
        if self._client is not None:
            return
        if not Config.POLYMARKET_API_KEY:
            raise RuntimeError("POLYMARKET_API_KEY не задан")
        from py_clob_client.client import ClobClient
        self._client = ClobClient(
            host="https://clob.polymarket.com",
            key=Config.POLYGON_PRIVATE_KEY,
            chain_id=137,
            creds={
                "api_key": Config.POLYMARKET_API_KEY,
                "api_secret": Config.POLYMARKET_API_SECRET,
                "api_passphrase": Config.POLYMARKET_API_PASSPHRASE,
            },
        )

    async def get_markets(self) -> list[dict]:
        try:
            self._ensure_client()
            markets = self._client.get_markets()
            return markets.get("data", [])
        except Exception as e:
            logger.error(f"Polymarket get_markets: {e}")
            return []

    async def place_order(
        self,
        token_id: str,
        side: str,
        size: float,
        price: float,
    ) -> dict:
        logger.info(f"Polymarket order: {side} {size} @ {price} token={token_id}")
        if Config.is_paper():
            logger.warning("Paper mode: реальный ордер не отправляется")
            return {"status": "paper", "token_id": token_id}
        try:
            self._ensure_client()
            order = self._client.create_and_post_order({
                "token_id": token_id,
                "price": price,
                "size": size,
                "side": side,
            })
            return order
        except Exception as e:
            logger.error(f"Polymarket place_order: {e}")
            raise
