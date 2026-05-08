"""
Стратегия S6: Cross-Platform Arbitrage (Phase 3).

Идея: один и тот же вопрос торгуется на Polymarket и Kalshi.
Если котировки расходятся на > 3% с учётом комиссий — покупаем дешёвую
сторону и продаём дорогую, фиксируем безрисковую прибыль.

Пример:
  Polymarket: "ФРС снизит ставку в июне?" — YES @ 42%
  Kalshi:     "Fed cut June?"              — YES @ 47%
  Edge: 5% — покупаем YES на Polymarket, продаём YES на Kalshi

Требования:
  - Аккаунты на обеих платформах с балансом
  - Соответствие вопросов (матчинг через Claude или эвристики)
  - Оба ордера должны исполниться — иначе позиция не закрыта
  - Комиссия Polymarket: 2% | Kalshi: ~2%
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from loguru import logger


@dataclass
class ArbOpportunity:
    """Одна арбитражная возможность между двумя платформами."""
    poly_market_id: str
    poly_question: str
    poly_price_yes: float       # цена YES на Polymarket

    kalshi_ticker: str
    kalshi_question: str
    kalshi_price_yes: float     # цена YES на Kalshi

    edge: float                 # разница после комиссий (+ = торгуем)
    direction: str              # "BUY_POLY_SELL_KALSHI" | "BUY_KALSHI_SELL_POLY"
    confidence: float           # насколько уверены в совпадении вопросов
    detected_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    )


POLY_FEE   = 0.02   # 2% комиссия Polymarket
KALSHI_FEE = 0.02   # ~2% комиссия Kalshi
MIN_NET_EDGE = 0.03 # минимальный edge после комиссий


class CrossPlatformArbStrategy:
    """
    S6: Cross-Platform Arbitrage между Polymarket и Kalshi.

    Алгоритм:
    1. Получаем список рынков с обеих платформ
    2. Матчим похожие вопросы (по ключевым словам / эмбеддингам)
    3. Сравниваем котировки YES
    4. Если разница > MIN_NET_EDGE → возможность для арбитража
    5. Отправляем ордера на обе платформы одновременно

    Риски:
    - Execution risk: один ордер исполнится, другой — нет
    - Liquidity risk: нет встречной стороны нужного объёма
    - Matching risk: вопросы похожи, но отличаются (другая дата, формулировка)
    """

    def __init__(self, min_edge: float = MIN_NET_EDGE):
        self.min_edge = min_edge

    def find_opportunities(
        self,
        poly_markets: list[dict],
        kalshi_markets: list[dict],
        min_match_confidence: float = 0.80,
    ) -> list[ArbOpportunity]:
        """
        Ищем арбитражные возможности между двумя списками рынков.

        Args:
            poly_markets:  [{"id", "question", "yes_price"}, ...]
            kalshi_markets: [{"ticker", "title", "yes_bid"}, ...]
            min_match_confidence: минимальная уверенность в совпадении вопросов
        """
        opportunities = []
        for poly in poly_markets:
            poly_price = poly.get("yes_price", 0.5)
            if not (0.02 < poly_price < 0.98):
                continue  # неликвидные крайности

            for kalshi in kalshi_markets:
                confidence = _match_confidence(
                    poly.get("question", ""),
                    kalshi.get("title", ""),
                )
                if confidence < min_match_confidence:
                    continue

                kalshi_price = kalshi.get("yes_bid", 0.5)
                if not (0.02 < kalshi_price < 0.98):
                    continue

                opp = self._evaluate_pair(poly, kalshi, confidence)
                if opp:
                    opportunities.append(opp)
                    logger.info(
                        f"Arb найден: {opp.direction} "
                        f"edge={opp.edge:+.1%} "
                        f"conf={opp.confidence:.0%} | "
                        f"Poly={poly_price:.0%} vs Kalshi={kalshi_price:.0%}"
                    )

        opportunities.sort(key=lambda x: x.edge, reverse=True)
        return opportunities

    def _evaluate_pair(
        self,
        poly: dict,
        kalshi: dict,
        confidence: float,
    ) -> Optional[ArbOpportunity]:
        """Считаем edge с учётом двусторонних комиссий."""
        poly_price   = poly.get("yes_price", 0.5)
        kalshi_price = kalshi.get("yes_bid", 0.5)

        # Стоимость открытия + закрытия: 2 × (POLY_FEE + KALSHI_FEE)
        total_fees = POLY_FEE + KALSHI_FEE

        # Вариант 1: buy YES на Poly (дешевле), sell YES (buy NO) на Kalshi
        edge_buy_poly = kalshi_price - poly_price - total_fees
        # Вариант 2: buy YES на Kalshi (дешевле), sell YES (buy NO) на Poly
        edge_buy_kalshi = poly_price - kalshi_price - total_fees

        if edge_buy_poly >= self.min_edge:
            return ArbOpportunity(
                poly_market_id=poly["id"],
                poly_question=poly.get("question", ""),
                poly_price_yes=poly_price,
                kalshi_ticker=kalshi["ticker"],
                kalshi_question=kalshi.get("title", ""),
                kalshi_price_yes=kalshi_price,
                edge=edge_buy_poly,
                direction="BUY_POLY_SELL_KALSHI",
                confidence=confidence,
            )
        if edge_buy_kalshi >= self.min_edge:
            return ArbOpportunity(
                poly_market_id=poly["id"],
                poly_question=poly.get("question", ""),
                poly_price_yes=poly_price,
                kalshi_ticker=kalshi["ticker"],
                kalshi_question=kalshi.get("title", ""),
                kalshi_price_yes=kalshi_price,
                edge=edge_buy_kalshi,
                direction="BUY_KALSHI_SELL_POLY",
                confidence=confidence,
            )
        return None

    def position_size(
        self,
        opportunity: ArbOpportunity,
        balance: float,
        max_pct: float = 0.05,
    ) -> float:
        """Размер позиции: консервативно — 5% баланса, масштабируется с edge."""
        base = balance * max_pct
        # Масштабируем по edge — больше edge → больше позиция (до max_pct)
        scale = min(1.0, opportunity.edge / 0.10)
        return round(base * scale, 2)


def _match_confidence(question_a: str, question_b: str) -> float:
    """
    Эвристическая оценка схожести двух вопросов.
    Phase 3: заменить на sentence embeddings (sentence-transformers).

    Текущий подход: пересечение ключевых слов.
    """
    def _tokens(text: str) -> set:
        import re
        words = re.findall(r"\b[a-zA-Z]{3,}\b", text.lower())
        # Стоп-слова
        stop = {"the", "will", "does", "this", "that", "with", "from",
                "have", "been", "are", "for", "and", "not", "per"}
        return {w for w in words if w not in stop}

    tokens_a = _tokens(question_a)
    tokens_b = _tokens(question_b)
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    union = tokens_a | tokens_b
    jaccard = len(intersection) / len(union)
    # Jaccard 0.4+ считаем хорошим совпадением
    return min(1.0, jaccard / 0.4)
