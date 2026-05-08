"""Execution Layer: Kalshi Trading API (Phase 2)."""
from loguru import logger

from config import Config


class KalshiClient:
    """
    Обёртка над Kalshi Trading API v2.
    Документация: https://trading-api.readme.io/reference
    """

    BASE_URL = "https://trading-api.kalshi.com/trade-api/v2"

    def __init__(self):
        self._session = None
        self._token: str = ""

    async def _ensure_session(self):
        if self._session is not None:
            return
        if not Config.KALSHI_API_KEY or not Config.KALSHI_API_SECRET:
            raise RuntimeError("KALSHI_API_KEY / KALSHI_API_SECRET не заданы")
        import aiohttp
        self._session = aiohttp.ClientSession(
            base_url=self.BASE_URL,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Token {await self._login()}",
            },
            timeout=aiohttp.ClientTimeout(total=5),
        )

    async def _login(self) -> str:
        """Получаем Bearer-токен через email/password."""
        import aiohttp
        async with aiohttp.ClientSession() as s:
            resp = await s.post(
                f"{self.BASE_URL}/log_in",
                json={
                    "email": Config.KALSHI_EMAIL,
                    "password": Config.KALSHI_API_SECRET,
                },
            )
            data = await resp.json()
            token = data.get("token", "")
            if not token:
                raise RuntimeError(f"Kalshi login failed: {data}")
            self._token = token
            logger.info("Kalshi: авторизация успешна")
            return token

    async def get_markets(
        self,
        status: str = "open",
        series_ticker: str = "",
        limit: int = 100,
    ) -> list[dict]:
        """Список активных рынков."""
        try:
            await self._ensure_session()
            params: dict = {"status": status, "limit": limit}
            if series_ticker:
                params["series_ticker"] = series_ticker
            async with self._session.get("/markets", params=params) as resp:
                data = await resp.json()
                markets = data.get("markets", [])
                logger.debug(f"Kalshi: получено {len(markets)} рынков")
                return markets
        except Exception as e:
            logger.error(f"Kalshi get_markets: {e}")
            return []

    async def get_market(self, ticker: str) -> dict:
        """Данные одного рынка по тикеру."""
        try:
            await self._ensure_session()
            async with self._session.get(f"/markets/{ticker}") as resp:
                data = await resp.json()
                return data.get("market", {})
        except Exception as e:
            logger.error(f"Kalshi get_market {ticker}: {e}")
            return {}

    async def get_orderbook(self, ticker: str) -> dict:
        """Стакан ордеров: bids/asks для YES и NO."""
        try:
            await self._ensure_session()
            async with self._session.get(f"/markets/{ticker}/orderbook") as resp:
                data = await resp.json()
                ob = data.get("orderbook", {})
                yes_bids = ob.get("yes", [])
                yes_bid = yes_bids[0][0] / 100 if yes_bids else None
                no_bids = ob.get("no", [])
                no_bid = no_bids[0][0] / 100 if no_bids else None
                return {
                    "ticker": ticker,
                    "yes_bid": yes_bid,
                    "no_bid": no_bid,
                    "yes_ask": (1 - no_bid) if no_bid else None,
                    "no_ask": (1 - yes_bid) if yes_bid else None,
                    "raw": ob,
                }
        except Exception as e:
            logger.error(f"Kalshi orderbook {ticker}: {e}")
            return {}

    async def place_order(
        self,
        ticker: str,
        side: str,
        action: str,
        count: int,
        price_cents: int,
        order_type: str = "limit",
    ) -> dict:
        """
        Размещаем ордер.

        Args:
            ticker: тикер рынка (напр., "KXBTC-24DEC31-T100000")
            side: "yes" | "no"
            action: "buy" | "sell"
            count: количество контрактов
            price_cents: цена в центах (1..99)
            order_type: "limit" | "market"
        """
        logger.info(
            f"Kalshi order: {action.upper()} {side.upper()} {count}x "
            f"@ {price_cents}¢ | {ticker}"
        )
        if Config.is_paper():
            logger.warning("Paper mode: реальный ордер не отправляется")
            return {
                "status": "paper",
                "ticker": ticker,
                "side": side,
                "action": action,
                "count": count,
                "price_cents": price_cents,
            }
        try:
            await self._ensure_session()
            payload = {
                "ticker": ticker,
                "client_order_id": _generate_order_id(),
                "type": order_type,
                "action": action,
                "side": side,
                "count": count,
                "yes_price": price_cents if side == "yes" else 100 - price_cents,
                "no_price": price_cents if side == "no" else 100 - price_cents,
            }
            async with self._session.post("/orders", json=payload) as resp:
                data = await resp.json()
                if resp.status != 201:
                    logger.error(f"Kalshi order error {resp.status}: {data}")
                    raise RuntimeError(f"Kalshi order failed: {data}")
                logger.info(f"Kalshi order placed: {data.get('order', {}).get('order_id')}")
                return data.get("order", {})
        except Exception as e:
            logger.error(f"Kalshi place_order: {e}")
            raise

    async def get_positions(self) -> list[dict]:
        """Текущие открытые позиции."""
        try:
            await self._ensure_session()
            async with self._session.get("/portfolio/positions") as resp:
                data = await resp.json()
                return data.get("market_positions", [])
        except Exception as e:
            logger.error(f"Kalshi get_positions: {e}")
            return []

    async def get_balance(self) -> float:
        """Баланс в центах → USD."""
        try:
            await self._ensure_session()
            async with self._session.get("/portfolio/balance") as resp:
                data = await resp.json()
                balance_cents = data.get("balance", 0)
                return balance_cents / 100
        except Exception as e:
            logger.error(f"Kalshi get_balance: {e}")
            return 0.0

    async def close(self):
        if self._session:
            await self._session.close()
            self._session = None


def _generate_order_id() -> str:
    import uuid
    return str(uuid.uuid4())
