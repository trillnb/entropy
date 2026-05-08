"""Execution Layer: ccxt wrapper для Bybit/MEXC/Binance (Phase 2)."""
import asyncio
from typing import Optional

import ccxt.async_support as ccxt
from loguru import logger

from config import Config


class CryptoExchange:
    """
    Единый интерфейс к крипто-биржам через ccxt.
    Поддерживает spot и futures (Bybit, MEXC, Binance).
    """

    SUPPORTED = ("bybit", "mexc", "binance")

    def __init__(self, exchange_id: str = "bybit"):
        if exchange_id not in self.SUPPORTED:
            raise ValueError(f"Биржа {exchange_id!r} не поддерживается. Варианты: {self.SUPPORTED}")
        self._exchange_id = exchange_id
        self._exchange: Optional[ccxt.Exchange] = None

    async def _get_exchange(self) -> ccxt.Exchange:
        if self._exchange is not None:
            return self._exchange
        cls = getattr(ccxt, self._exchange_id)
        params: dict = {"enableRateLimit": True}
        if Config.BYBIT_API_KEY and self._exchange_id == "bybit":
            params["apiKey"] = Config.BYBIT_API_KEY
            params["secret"] = Config.BYBIT_API_SECRET
        self._exchange = cls(params)
        return self._exchange

    # ── Рыночные данные ──────────────────────────────────────────────────────

    async def get_price(self, symbol: str) -> float:
        """Последняя цена."""
        try:
            ex = await self._get_exchange()
            ticker = await ex.fetch_ticker(symbol)
            return float(ticker["last"])
        except Exception as e:
            logger.error(f"{self._exchange_id} get_price {symbol}: {e}")
            raise

    async def get_orderbook(self, symbol: str, limit: int = 20) -> dict:
        """Стакан ордеров: bid/ask/spread."""
        try:
            ex = await self._get_exchange()
            ob = await ex.fetch_order_book(symbol, limit=limit)
            best_bid = ob["bids"][0][0] if ob["bids"] else 0.0
            best_ask = ob["asks"][0][0] if ob["asks"] else 0.0
            spread = best_ask - best_bid
            return {
                "symbol": symbol,
                "bid": best_bid,
                "ask": best_ask,
                "spread": spread,
                "spread_pct": spread / best_bid if best_bid else 0.0,
                "bids": ob["bids"][:5],
                "asks": ob["asks"][:5],
            }
        except Exception as e:
            logger.error(f"{self._exchange_id} orderbook {symbol}: {e}")
            raise

    # ── Торговля ─────────────────────────────────────────────────────────────

    async def place_limit_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        params: Optional[dict] = None,
    ) -> dict:
        """
        Limit-ордер. В paper-режиме логирует без отправки.

        Args:
            symbol: напр. "BTC/USDT"
            side: "buy" | "sell"
            amount: количество в базовой валюте
            price: цена в котируемой валюте
            params: доп. параметры ccxt (напр. {"reduceOnly": True})
        """
        logger.info(
            f"{self._exchange_id} LIMIT {side.upper()} {amount} {symbol} @ {price}"
        )
        if Config.is_paper():
            logger.warning("Paper mode: реальный ордер не отправляется")
            return {
                "status": "paper",
                "symbol": symbol,
                "side": side,
                "amount": amount,
                "price": price,
            }
        try:
            ex = await self._get_exchange()
            # Slippage защита: проверяем что цена не сдвинулась > 1%
            current = await self.get_price(symbol)
            slippage = abs(current - price) / price
            if slippage > 0.01:
                raise RuntimeError(
                    f"Slippage защита: цена сдвинулась {slippage:.1%} "
                    f"(current={current}, target={price})"
                )
            order = await ex.create_limit_order(symbol, side, amount, price, params or {})
            logger.info(f"{self._exchange_id} order placed: {order.get('id')}")
            return order
        except Exception as e:
            logger.error(f"{self._exchange_id} place_limit_order: {e}")
            raise

    async def place_market_order(
        self,
        symbol: str,
        side: str,
        amount: float,
    ) -> dict:
        """Market-ордер — только для экстренного закрытия стопа."""
        logger.warning(
            f"{self._exchange_id} MARKET {side.upper()} {amount} {symbol} (аварийное закрытие)"
        )
        if Config.is_paper():
            return {"status": "paper", "symbol": symbol, "side": side, "amount": amount}
        try:
            ex = await self._get_exchange()
            order = await ex.create_market_order(symbol, side, amount)
            return order
        except Exception as e:
            logger.error(f"{self._exchange_id} place_market_order: {e}")
            raise

    async def cancel_order(self, order_id: str, symbol: str) -> dict:
        try:
            ex = await self._get_exchange()
            return await ex.cancel_order(order_id, symbol)
        except Exception as e:
            logger.error(f"{self._exchange_id} cancel_order {order_id}: {e}")
            raise

    async def get_open_orders(self, symbol: Optional[str] = None) -> list[dict]:
        try:
            ex = await self._get_exchange()
            return await ex.fetch_open_orders(symbol)
        except Exception as e:
            logger.error(f"{self._exchange_id} get_open_orders: {e}")
            return []

    async def get_balance(self) -> dict:
        """Баланс: {'USDT': {'free': ..., 'used': ..., 'total': ...}}."""
        try:
            ex = await self._get_exchange()
            bal = await ex.fetch_balance()
            return {k: v for k, v in bal["total"].items() if v and v > 0}
        except Exception as e:
            logger.error(f"{self._exchange_id} get_balance: {e}")
            return {}

    # ── WebSocket (для S4 Latency Arbitrage) ─────────────────────────────────

    async def watch_price(self, symbol: str, callback) -> None:
        """
        Подписка на real-time цену через WebSocket (ccxt pro).
        callback(symbol, price, timestamp_ms) вызывается при каждом тике.

        Используется в S4 Latency Arbitrage.
        Требует ccxt[async] с поддержкой watchTicker.
        """
        try:
            ex = await self._get_exchange()
            if not hasattr(ex, "watch_ticker"):
                raise RuntimeError(f"{self._exchange_id} не поддерживает WebSocket watch_ticker")
            logger.info(f"{self._exchange_id} WebSocket подписка: {symbol}")
            while True:
                ticker = await ex.watch_ticker(symbol)
                price = float(ticker.get("last", 0))
                ts_ms = float(ticker.get("timestamp", 0))
                if price > 0:
                    await callback(symbol, price, ts_ms)
        except asyncio.CancelledError:
            logger.info(f"{self._exchange_id} WebSocket отписка: {symbol}")
        except Exception as e:
            logger.error(f"{self._exchange_id} watch_price {symbol}: {e}")
            raise

    async def close(self):
        if self._exchange:
            await self._exchange.close()
            self._exchange = None
