"""
Data Layer: макроэкономические данные через FRED API (Phase 2).
St. Louis Fed: https://fred.stlouisfed.org/docs/api/fred/

Ключевые серии:
  FEDFUNDS  — ставка ФРС (%)
  CPIAUCSL  — CPI (индекс потребительских цен)
  GDP       — ВВП США (квартальные данные)
  DGS10     — доходность 10-летних трежерис
  UNRATE    — безработица (%)
  T10YIE    — инфляционные ожидания 10 лет
"""
import asyncio
from datetime import datetime, timezone
from typing import Optional

import aiohttp
from loguru import logger

from config import Config

FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"
TIMEOUT = aiohttp.ClientTimeout(total=5)

# Серии которые мы мониторим
SERIES = {
    "fed_rate":       "FEDFUNDS",   # ставка ФРС, ежемесячно
    "cpi":            "CPIAUCSL",   # CPI, ежемесячно
    "gdp":            "GDP",        # ВВП, квартально
    "treasury_10y":   "DGS10",      # доходность трежерис, ежедневно
    "unemployment":   "UNRATE",     # безработица, ежемесячно
    "inflation_exp":  "T10YIE",     # инфляционные ожидания, ежедневно
}


async def fetch_series(series_id: str, limit: int = 1) -> Optional[float]:
    """Последнее значение FRED-серии."""
    if not Config.FRED_API_KEY:
        logger.debug(f"FRED: ключ не задан, пропускаем {series_id}")
        return None
    params = {
        "series_id": series_id,
        "api_key": Config.FRED_API_KEY,
        "file_type": "json",
        "limit": limit,
        "sort_order": "desc",
    }
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
            async with s.get(FRED_BASE, params=params) as r:
                data = await r.json()
                obs = data.get("observations", [])
                if not obs:
                    return None
                val_str = obs[0].get("value", ".")
                if val_str == ".":
                    return None
                return float(val_str)
    except Exception as e:
        logger.warning(f"FRED {series_id}: {e}")
        return None


async def fetch_all() -> dict:
    """
    Получаем все макро-показатели параллельно.

    Returns:
        {
            "fed_rate": 5.33,         # % годовых
            "cpi": 314.18,            # индекс
            "gdp": 27360.0,           # млрд USD
            "treasury_10y": 4.28,     # % годовых
            "unemployment": 3.9,      # %
            "inflation_exp": 2.27,    # %
            "fetched_at": "2026-05-08T..."
        }
    """
    tasks = {key: fetch_series(sid) for key, sid in SERIES.items()}
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    data: dict = {}
    for key, result in zip(tasks.keys(), results):
        if isinstance(result, Exception):
            logger.warning(f"FRED {key}: {result}")
            data[key] = None
        else:
            data[key] = result
    data["fetched_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    logger.info(
        f"FRED: fed_rate={data.get('fed_rate')}% "
        f"cpi={data.get('cpi')} "
        f"10y={data.get('treasury_10y')}%"
    )
    return data


def macro_regime_signal(macro: dict) -> str:
    """
    Грубая оценка макро-режима по данным FRED.
    Используется как один из входов для Brain Layer.

    Returns: "RISK_ON" | "RISK_OFF" | "NEUTRAL"
    """
    fed_rate = macro.get("fed_rate")
    inflation_exp = macro.get("inflation_exp")
    unemployment = macro.get("unemployment")
    treasury_10y = macro.get("treasury_10y")

    if any(v is None for v in [fed_rate, inflation_exp, unemployment]):
        return "NEUTRAL"

    risk_off_signals = 0
    risk_on_signals = 0

    # Высокая ставка ФРС — давление на риск-активы
    if fed_rate > 5.0:
        risk_off_signals += 1
    elif fed_rate < 3.0:
        risk_on_signals += 1

    # Инфляционные ожидания > 3% — ФРС будет держать высокую ставку
    if inflation_exp and inflation_exp > 3.0:
        risk_off_signals += 1
    elif inflation_exp and inflation_exp < 2.0:
        risk_on_signals += 1

    # Высокая безработица — экономика замедляется
    if unemployment > 5.0:
        risk_off_signals += 1
    elif unemployment < 4.0:
        risk_on_signals += 1

    # Инвертированная кривая (10y < fed_rate) — рецессия
    if treasury_10y and treasury_10y < fed_rate - 0.5:
        risk_off_signals += 2

    if risk_off_signals >= 2:
        return "RISK_OFF"
    if risk_on_signals >= 2:
        return "RISK_ON"
    return "NEUTRAL"
