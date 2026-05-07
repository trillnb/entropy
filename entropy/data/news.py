"""Data Layer: новостной pipeline — CryptoPanic + NewsAPI."""
import asyncio
from datetime import datetime, timezone
from typing import Optional

import aiohttp
from loguru import logger

from config import Config

TIMEOUT = aiohttp.ClientTimeout(total=3)


async def _fetch_cryptopanic(session: aiohttp.ClientSession) -> list[dict]:
    if not Config.CRYPTOPANIC_API_KEY:
        return []
    url = "https://cryptopanic.com/api/v1/posts/"
    params = {
        "auth_token": Config.CRYPTOPANIC_API_KEY,
        "filter": "hot",
        "kind": "news",
        "public": "true",
    }
    try:
        async with session.get(url, params=params, timeout=TIMEOUT) as r:
            data = await r.json()
            return [
                {
                    "source": "cryptopanic",
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "published_at": item.get("published_at", ""),
                    "votes_positive": item.get("votes", {}).get("positive", 0),
                    "votes_negative": item.get("votes", {}).get("negative", 0),
                }
                for item in data.get("results", [])[:20]
            ]
    except Exception as e:
        logger.warning(f"CryptoPanic error: {e}")
        return []


async def _fetch_newsapi(session: aiohttp.ClientSession, query: str = "crypto bitcoin") -> list[dict]:
    if not Config.NEWS_API_KEY:
        return []
    url = "https://newsapi.org/v2/everything"
    params = {
        "apiKey": Config.NEWS_API_KEY,
        "q": query,
        "language": "en",
        "sortBy": "publishedAt",
        "pageSize": 20,
    }
    try:
        async with session.get(url, params=params, timeout=TIMEOUT) as r:
            data = await r.json()
            return [
                {
                    "source": "newsapi",
                    "title": art.get("title", ""),
                    "description": art.get("description", ""),
                    "url": art.get("url", ""),
                    "published_at": art.get("publishedAt", ""),
                }
                for art in data.get("articles", [])[:20]
            ]
    except Exception as e:
        logger.warning(f"NewsAPI error: {e}")
        return []


async def fetch_news(query: str = "crypto bitcoin prediction market") -> list[dict]:
    """Параллельный сбор из обоих источников."""
    async with aiohttp.ClientSession() as session:
        cp, na = await asyncio.gather(
            _fetch_cryptopanic(session),
            _fetch_newsapi(session, query),
        )
    news = cp + na
    logger.info(f"Новостей получено: {len(news)} (cp={len(cp)}, newsapi={len(na)})")
    return news


def mock_news() -> list[dict]:
    return [
        {
            "source": "mock",
            "title": "Bitcoin breaks new ATH as institutional demand surges",
            "published_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        },
        {
            "source": "mock",
            "title": "Fed holds rates steady, crypto markets rally",
            "published_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        },
        {
            "source": "mock",
            "title": "Polymarket volume hits record on US election markets",
            "published_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        },
    ]


async def get_news(query: str = "crypto bitcoin prediction market") -> list[dict]:
    if not Config.CRYPTOPANIC_API_KEY and not Config.NEWS_API_KEY:
        logger.warning("Новостные API не заданы — используются mock-данные")
        return mock_news()
    return await fetch_news(query)
