"""
Стратегия S3: News-Based Event Trading на Polymarket.
Claude оценивает новость и сравнивает с рыночной ценой.
"""
from dataclasses import dataclass
from typing import Optional

from loguru import logger

from config import Config
from entropy.stochastic.bayesian import BayesianUpdater, NewsSignal
from entropy.stochastic.kl_divergence import InformationEdgeAnalyzer


@dataclass
class EventSignal:
    action: str           # BUY | SELL | HOLD
    direction: str        # YES | NO | ""
    our_prob: float
    market_price: float
    edge: float
    kl: float
    score: float
    reason: str
    market_question: str = ""


def analyze_event(
    market_question: str,
    market_price: float,
    news: list[dict],
    prior_prob: float = 0.5,
    claude_prob: Optional[float] = None,
) -> EventSignal:
    """
    Анализирует prediction market event через новости + байес.

    market_price: текущая рыночная вероятность (0..1)
    claude_prob:  если задан — используется вместо байесовской оценки
    """
    # Байесовское обновление по новостям
    updater = BayesianUpdater(prior=prior_prob)
    signals = []
    for n in news:
        title = n.get("title", "")
        if not title:
            continue
        sentiment = BayesianUpdater.sentiment_from_keywords(title)
        # Дополнительная релевантность: если вопрос упомянут в заголовке
        relevance = _check_relevance(market_question, title)
        if relevance > 0:
            signals.append(NewsSignal(title, sentiment, relevance))

    bayesian_prob = updater.update_batch(signals) if signals else prior_prob

    # Если Claude дал оценку — ансамбль 50/50
    if claude_prob is not None:
        our_prob = 0.5 * bayesian_prob + 0.5 * claude_prob
    else:
        our_prob = bayesian_prob

    # Edge analysis
    analyzer = InformationEdgeAnalyzer()
    edge_data = analyzer.analyze(our_prob, market_price)
    edge = edge_data["edge"]
    kl = edge_data["kl_divergence"]
    score = edge_data["score_10"]

    # Фильтр минимального edge
    if abs(edge) < Config.MIN_EDGE or kl < Config.MIN_KL_DIVERGENCE or score < 2:
        logger.debug(
            f"EventSignal HOLD: edge={edge:.3f} kl={kl:.4f} score={score:.1f}"
        )
        return EventSignal(
            "HOLD", "", our_prob, market_price, edge, kl, score,
            reason=f"edge={edge:.2%} kl={kl:.4f} score={score:.1f} — ниже порогов",
            market_question=market_question,
        )

    direction = "YES" if edge > 0 else "NO"
    action = "BUY"
    reason = (
        f"Event edge: наша={our_prob:.2%} рынок={market_price:.2%} "
        f"edge={edge:+.2%} KL={kl:.4f} score={score:.1f}"
    )
    logger.info(f"EventSignal {action} {direction}: {reason}")
    return EventSignal(
        action, direction, our_prob, market_price, edge, kl, score,
        reason=reason, market_question=market_question,
    )


def _check_relevance(question: str, title: str) -> float:
    """Возвращает 0.5..1.5 — насколько новость релевантна вопросу."""
    q_words = set(question.lower().split())
    t_words = set(title.lower().split())
    # Убираем стоп-слова
    stop = {"the", "a", "an", "is", "will", "to", "of", "in", "by", "?", ""}
    q_words -= stop
    t_words -= stop
    if not q_words:
        return 0.5
    overlap = len(q_words & t_words) / len(q_words)
    return min(1.5, 0.5 + overlap)
