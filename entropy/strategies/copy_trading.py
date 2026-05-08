"""
Стратегия S7: Copy-Trading on-chain (Phase 3).

Идея: некоторые кошельки на Polymarket стабильно обгоняют рынок.
Мы отслеживаем их через Polygonscan API и копируем ставки с небольшой
задержкой (~1-5 сек) — быстрее, чем большинство участников рынка.

Источники данных:
  - Polygonscan API: события Transfer/OrderPlaced для USDC на Polymarket
  - Polymarket CLOB API: текущие котировки по market_id из транзакции

Ограничения:
  - Не гарантирует прибыль — умные деньги тоже ошибаются
  - Latency ~5-30 сек от on-chain подтверждения до нашего ордера
  - Нужен Polygonscan API key (бесплатно до 5 rps)
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import aiohttp
from loguru import logger

from config import Config

POLYGONSCAN_BASE = "https://api.polygonscan.com/api"
TIMEOUT = aiohttp.ClientTimeout(total=5)

# Контракт Polymarket USDC Conditional Token (для фильтрации событий)
POLYMARKET_CTF = "0x4d97dcd97ec945f40cf65f87097ace5ea0476045"


@dataclass
class WalletStats:
    address: str
    total_trades: int = 0
    win_rate: float = 0.0
    avg_edge: float = 0.0        # средний edge vs рынок
    total_pnl_usdc: float = 0.0
    score: float = 0.0           # итоговый рейтинг (0..10)
    last_active: Optional[str] = None


@dataclass
class CopySignal:
    action: str              # "COPY_BUY" | "HOLD"
    market_id: str
    market_question: str
    side: str                # "YES" | "NO"
    size_usdc: float         # размер оригинальной ставки
    copy_size_usdc: float    # наш размер (меньше)
    wallet: str              # адрес который копируем
    wallet_score: float      # рейтинг кошелька
    market_price: float      # текущая цена
    reason: str
    detected_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    )


class CopyTradingStrategy:
    """
    S7: Копирует ставки топ-кошельков Polymarket.

    Жизненный цикл:
    1. watch_wallets()   — периодически проверяем транзакции топ-кошельков
    2. _score_wallet()   — оцениваем исторический win rate
    3. evaluate_tx()     — стоит ли копировать конкретную транзакцию
    4. CopySignal        — сигнал для Execution Layer
    """

    MIN_WALLET_SCORE = 6.0      # минимальный рейтинг кошелька для копирования
    MIN_ORIG_SIZE = 50.0        # минимальный размер оригинальной ставки ($)
    COPY_FRACTION = 0.20        # копируем 20% от оригинального размера
    MAX_COPY_SIZE = 200.0       # но не более $200
    MAX_SIGNAL_AGE_SEC = 30     # сигнал устаревает через 30 сек

    def __init__(self, tracked_wallets: list[str] | None = None):
        # Список известных прибыльных кошельков — пополняется автоматически
        self._tracked: list[str] = tracked_wallets or []
        self._wallet_stats: dict[str, WalletStats] = {}
        self._last_tx: dict[str, str] = {}  # wallet → последний known tx hash

    # ── Основной интерфейс ────────────────────────────────────────────────────

    async def fetch_top_wallets(
        self,
        market_id: str,
        top_n: int = 20,
    ) -> list[WalletStats]:
        """
        Получаем топ-кошельки по прибыльности на конкретном рынке
        через Polygonscan API.
        """
        if not Config.POLYGONSCAN_API_KEY:
            logger.debug("POLYGONSCAN_API_KEY не задан")
            return []
        try:
            txs = await self._fetch_market_txs(market_id)
            wallets = self._extract_wallets(txs)
            stats = [await self._score_wallet(w) for w in wallets[:top_n * 2]]
            stats = [s for s in stats if s.total_trades >= 5]  # минимум 5 сделок
            stats.sort(key=lambda s: s.score, reverse=True)
            self._wallet_stats.update({s.address: s for s in stats})
            logger.info(
                f"CopyTrading: найдено {len(stats)} кошельков, "
                f"топ score={stats[0].score:.1f}" if stats else "нет данных"
            )
            return stats[:top_n]
        except Exception as e:
            logger.error(f"CopyTrading fetch_top_wallets: {e}")
            return []

    async def watch_wallets(self, callback) -> None:
        """
        Бесконечный цикл мониторинга транзакций топ-кошельков.
        callback(signal: CopySignal) вызывается при обнаружении новой ставки.

        Запускать через asyncio.create_task(strategy.watch_wallets(cb)).
        """
        logger.info(f"CopyTrading: мониторинг {len(self._tracked)} кошельков")
        while True:
            for wallet in list(self._tracked):
                try:
                    new_txs = await self._fetch_new_txs(wallet)
                    for tx in new_txs:
                        signal = await self.evaluate_tx(tx, wallet)
                        if signal and signal.action == "COPY_BUY":
                            await callback(signal)
                except Exception as e:
                    logger.warning(f"CopyTrading watch {wallet[:8]}...: {e}")
            await asyncio.sleep(5)  # проверяем каждые 5 секунд

    async def evaluate_tx(self, tx: dict, wallet: str) -> Optional[CopySignal]:
        """
        Оцениваем транзакцию — стоит ли копировать.
        """
        stats = self._wallet_stats.get(wallet)
        if not stats or stats.score < self.MIN_WALLET_SCORE:
            return None

        # Парсим транзакцию — что именно ставил кошелёк
        market_id = tx.get("market_id", "")
        side = tx.get("side", "YES")
        size_usdc = float(tx.get("size_usdc", 0))
        market_price = float(tx.get("price", 0.5))
        question = tx.get("question", market_id)

        if size_usdc < self.MIN_ORIG_SIZE:
            return CopySignal(
                "HOLD", market_id, question, side, size_usdc, 0, wallet,
                stats.score, market_price,
                f"Маленькая ставка: ${size_usdc:.0f} < ${self.MIN_ORIG_SIZE}",
            )

        # Проверяем возраст сигнала
        tx_ts_str = tx.get("timestamp", "")
        if tx_ts_str:
            try:
                tx_ts = datetime.fromisoformat(tx_ts_str)
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                age = (now - tx_ts).total_seconds()
                if age > self.MAX_SIGNAL_AGE_SEC:
                    return None
            except ValueError:
                pass

        copy_size = min(size_usdc * self.COPY_FRACTION, self.MAX_COPY_SIZE)
        reason = (
            f"Copy от {wallet[:8]}... "
            f"(score={stats.score:.1f} WR={stats.win_rate:.0%}) "
            f"ставит {side} ${size_usdc:.0f} @ {market_price:.0%}"
        )
        logger.info(f"CopyTrading COPY_BUY: {reason}")
        return CopySignal(
            "COPY_BUY", market_id, question, side,
            size_usdc, copy_size, wallet, stats.score, market_price, reason,
        )

    def add_wallet(self, address: str):
        """Добавить кошелёк в список мониторинга."""
        if address not in self._tracked:
            self._tracked.append(address)
            logger.info(f"CopyTrading: добавлен кошелёк {address[:8]}...")

    def remove_wallet(self, address: str):
        self._tracked = [w for w in self._tracked if w != address]

    # ── Приватные методы ──────────────────────────────────────────────────────

    async def _fetch_market_txs(self, market_id: str) -> list[dict]:
        """Транзакции по конкретному рынку через Polygonscan."""
        params = {
            "module": "account",
            "action": "tokentx",
            "contractaddress": POLYMARKET_CTF,
            "address": market_id,
            "startblock": 0,
            "endblock": 99999999,
            "sort": "desc",
            "apikey": Config.POLYGONSCAN_API_KEY,
        }
        async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
            async with s.get(POLYGONSCAN_BASE, params=params) as r:
                data = await r.json()
                return data.get("result", [])

    async def _fetch_new_txs(self, wallet: str) -> list[dict]:
        """Новые транзакции кошелька с последнего известного tx."""
        if not Config.POLYGONSCAN_API_KEY:
            return []
        params = {
            "module": "account",
            "action": "tokentx",
            "contractaddress": POLYMARKET_CTF,
            "address": wallet,
            "startblock": 0,
            "endblock": 99999999,
            "sort": "desc",
            "apikey": Config.POLYGONSCAN_API_KEY,
            "page": 1,
            "offset": 10,
        }
        try:
            async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
                async with s.get(POLYGONSCAN_BASE, params=params) as r:
                    data = await r.json()
                    txs = data.get("result", [])
                    last_known = self._last_tx.get(wallet)
                    new_txs = []
                    for tx in txs:
                        if tx.get("hash") == last_known:
                            break
                        new_txs.append(self._parse_tx(tx, wallet))
                    if txs:
                        self._last_tx[wallet] = txs[0].get("hash", "")
                    return new_txs
        except Exception as e:
            logger.warning(f"Polygonscan {wallet[:8]}...: {e}")
            return []

    async def _score_wallet(self, address: str) -> WalletStats:
        """
        Скоринг кошелька по историческим данным.
        Score = WR × 4 + avg_edge × 40 + log(trades) × 2  (max ~10)
        """
        # В реальности нужно брать данные из Polymarket API или нашей БД
        # Заглушка — возвращает базовый объект, наполняется при интеграции
        return WalletStats(
            address=address,
            total_trades=0,
            win_rate=0.0,
            avg_edge=0.0,
            total_pnl_usdc=0.0,
            score=0.0,
        )

    def _extract_wallets(self, txs: list[dict]) -> list[str]:
        """Уникальные адреса из транзакций."""
        seen = set()
        result = []
        for tx in txs:
            addr = tx.get("from", "")
            if addr and addr not in seen and addr != POLYMARKET_CTF:
                seen.add(addr)
                result.append(addr)
        return result

    @staticmethod
    def _parse_tx(tx: dict, wallet: str) -> dict:
        """Конвертируем сырую Polygonscan транзакцию в понятный формат."""
        value_raw = int(tx.get("value", "0"))
        size_usdc = value_raw / 1e6  # USDC = 6 decimals
        ts = datetime.fromtimestamp(
            int(tx.get("timeStamp", 0)), tz=timezone.utc
        ).replace(tzinfo=None).isoformat()
        return {
            "hash": tx.get("hash", ""),
            "wallet": wallet,
            "market_id": tx.get("to", ""),
            "side": "YES",         # уточняется через Polymarket API
            "size_usdc": size_usdc,
            "price": 0.5,          # уточняется через Polymarket API
            "question": "",
            "timestamp": ts,
        }
