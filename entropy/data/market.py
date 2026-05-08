"""Data Layer: OHLCV, order book, технические индикаторы."""
import asyncio
from datetime import datetime, timezone
from typing import Optional

import ccxt.async_support as ccxt
import pandas as pd
import ta
from loguru import logger

from config import Config


class MarketDataFetcher:
    def __init__(self, exchange_id: str = "bybit"):
        self._exchange_id = exchange_id
        self._exchange: Optional[ccxt.Exchange] = None

    async def _get_exchange(self) -> ccxt.Exchange:
        if self._exchange is None:
            cls = getattr(ccxt, self._exchange_id)
            self._exchange = cls({
                "apiKey": Config.BYBIT_API_KEY,
                "secret": Config.BYBIT_API_SECRET,
                "enableRateLimit": True,
            })
        return self._exchange

    async def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 200,
    ) -> pd.DataFrame:
        try:
            exchange = await self._get_exchange()
            raw = await exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
            df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
            df = df.set_index("timestamp")
            df = self._add_indicators(df)
            logger.debug(f"OHLCV {symbol} {timeframe}: {len(df)} свечей")
            return df
        except Exception as e:
            logger.error(f"Ошибка OHLCV {symbol}: {e}")
            raise

    def _add_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=14).rsi()
        macd = ta.trend.MACD(df["close"])
        df["macd"] = macd.macd()
        df["macd_signal"] = macd.macd_signal()
        df["macd_diff"] = macd.macd_diff()
        bb = ta.volatility.BollingerBands(df["close"], window=20, window_dev=2)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_lower"] = bb.bollinger_lband()
        df["bb_mid"] = bb.bollinger_mavg()
        df["ema50"] = ta.trend.EMAIndicator(df["close"], window=50).ema_indicator()
        df["ema200"] = ta.trend.EMAIndicator(df["close"], window=200).ema_indicator()
        df["atr"] = ta.volatility.AverageTrueRange(
            df["high"], df["low"], df["close"], window=14
        ).average_true_range()
        df["volume_sma"] = df["volume"].rolling(20).mean()
        return df

    async def fetch_order_book(self, symbol: str) -> dict:
        try:
            exchange = await self._get_exchange()
            ob = await exchange.fetch_order_book(symbol, limit=20)
            best_bid = ob["bids"][0][0] if ob["bids"] else 0
            best_ask = ob["asks"][0][0] if ob["asks"] else 0
            spread = best_ask - best_bid
            spread_pct = spread / best_bid if best_bid else 0
            return {
                "bid": best_bid,
                "ask": best_ask,
                "spread": spread,
                "spread_pct": spread_pct,
                "bids": ob["bids"][:5],
                "asks": ob["asks"][:5],
                "fetched_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            }
        except Exception as e:
            logger.error(f"Ошибка order book {symbol}: {e}")
            raise

    async def close(self):
        if self._exchange:
            await self._exchange.close()


class MockMarketDataFetcher:
    """Синтетические данные для работы без API."""

    async def fetch_ohlcv(self, symbol: str, timeframe: str = "1h", limit: int = 200) -> pd.DataFrame:
        import numpy as np
        np.random.seed(42)
        dates = pd.date_range(end=datetime.now(timezone.utc).replace(tzinfo=None), periods=limit, freq="h")
        # GBM: BTC ~60% annual vol → ~0.64% per hour, slight upward drift
        sigma_h = 0.60 / (8760 ** 0.5)
        mu_h = 0.10 / 8760
        returns = np.exp((mu_h - 0.5 * sigma_h ** 2) + sigma_h * np.random.randn(limit))
        price = 50_000 * np.cumprod(returns)
        noise = np.random.randn(limit) * sigma_h * 0.3
        df = pd.DataFrame({
            "open":   price * (1 + noise),
            "high":   price * (1 + abs(np.random.randn(limit)) * sigma_h * 1.5),
            "low":    price * (1 - abs(np.random.randn(limit)) * sigma_h * 1.5),
            "close":  price,
            "volume": np.random.uniform(100, 1000, limit),
        }, index=dates)
        df["high"] = df[["open", "high", "close"]].max(axis=1)
        df["low"] = df[["open", "low", "close"]].min(axis=1)
        df = MarketDataFetcher._add_indicators(MarketDataFetcher.__new__(MarketDataFetcher), df)
        logger.debug(f"Mock OHLCV {symbol} {timeframe}: {len(df)} свечей")
        return df

    async def fetch_order_book(self, symbol: str) -> dict:
        import numpy as np
        mid = 50_000.0
        return {
            "bid": mid - 10,
            "ask": mid + 10,
            "spread": 20.0,
            "spread_pct": 20 / mid,
            "bids": [[mid - i * 10, 1.0] for i in range(1, 6)],
            "asks": [[mid + i * 10, 1.0] for i in range(1, 6)],
            "fetched_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    async def close(self):
        pass


def get_market_fetcher() -> MarketDataFetcher | MockMarketDataFetcher:
    if Config.BYBIT_API_KEY:
        return MarketDataFetcher()
    logger.warning("BYBIT_API_KEY не задан — используется MockMarketDataFetcher")
    return MockMarketDataFetcher()
