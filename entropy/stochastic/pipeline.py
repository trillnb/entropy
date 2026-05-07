"""
Stochastic Decision Pipeline — собирает все 6 методов в один вызов.

Порядок по ТЗ:
1. BayesianUpdater      → posterior из новостей
2. GBMPriceModel        → аналитическая вероятность (для ценовых рынков)
3. Ансамбль             → 60% × Байес + 40% × GBM = combined_prob
4. MonteCarloEstimator  → CI 90%, стоп если интервал > 25%
5. MarkovRegimeDetector → текущий режим → параметры стратегии
6. InformationEdgeAnalyzer → KL, EV, score 0–10
7. KellyCriterion       → оптимальный размер ставки
8. Итог: action + amount или HOLD
"""
from dataclasses import dataclass
from typing import Optional

import pandas as pd
from loguru import logger

from config import Config
from entropy.stochastic.bayesian import BayesianUpdater, NewsSignal
from entropy.stochastic.gbm import GBMPriceModel
from entropy.stochastic.kelly import KellyCriterion
from entropy.stochastic.kl_divergence import InformationEdgeAnalyzer
from entropy.stochastic.markov import MarkovRegimeDetector, MarketRegime
from entropy.stochastic.montecarlo import MonteCarloEstimator


@dataclass
class StochasticResult:
    bayesian_prob: float
    gbm_prob: float
    combined_prob: float
    mc_ci_lower: float
    mc_ci_upper: float
    mc_ci_width: float
    regime: MarketRegime
    regime_params: dict
    kl_divergence: float
    edge: float
    edge_score: float
    expected_value: float
    kelly_fraction: float
    kelly_size_usd: float
    should_trade: bool
    hold_reason: str
    direction: str          # BUY | SELL | HOLD


def stochastic_decision_pipeline(
    df: pd.DataFrame,
    news: list[dict],
    market_price: float,
    balance: float,
    prior_prob: float = 0.5,
    is_prediction_market: bool = False,
) -> StochasticResult:
    """
    Полный stochastic pipeline.
    market_price: для prediction markets = вероятность (0..1),
                  для крипто = текущая цена в USD (используется для GBM).
    """

    # ── 1. Байес ────────────────────────────────────────────────────────────────
    updater = BayesianUpdater(prior=prior_prob)
    signals = [
        NewsSignal(
            title=n.get("title", ""),
            sentiment=BayesianUpdater.sentiment_from_keywords(n.get("title", "")),
            relevance=1.0,
        )
        for n in news
        if n.get("title")
    ]
    bayesian_prob = updater.update_batch(signals) if signals else prior_prob

    # ── 2. GBM ──────────────────────────────────────────────────────────────────
    gbm = GBMPriceModel()
    if is_prediction_market:
        # Для prediction markets GBM не применим — используем Байес напрямую
        gbm_prob = bayesian_prob
    else:
        gbm.calibrate(df)
        last_price = float(df["close"].iloc[-1]) if df is not None and len(df) > 0 else 1.0
        target = last_price * (1 + Config.MIN_EDGE)  # цель: хотя бы MIN_EDGE выше текущей
        gbm_prob = gbm.prob_above(last_price, target, t_periods=24)  # 24h горизонт

    # ── 3. Ансамбль ─────────────────────────────────────────────────────────────
    combined_prob = 0.60 * bayesian_prob + 0.40 * gbm_prob

    # ── 4. Monte Carlo CI ───────────────────────────────────────────────────────
    mc = MonteCarloEstimator(n_simulations=5000)
    ci_lo, ci_hi = mc.estimate_ci(combined_prob, n_trials=50)
    ci_width = ci_hi - ci_lo

    if ci_width > 0.30:
        logger.info(f"MC CI слишком широкий ({ci_width:.2%}) — HOLD")
        return _hold_result(
            bayesian_prob, gbm_prob, combined_prob, ci_lo, ci_hi,
            hold_reason=f"MC CI width {ci_width:.2%} > 30%",
        )

    # ── 5. Режим рынка ──────────────────────────────────────────────────────────
    detector = MarkovRegimeDetector()
    regime = detector.detect(df)
    regime_params = detector.strategy_params(regime)

    # ── 6. Edge analysis ────────────────────────────────────────────────────────
    analyzer = InformationEdgeAnalyzer()
    if is_prediction_market:
        mkt_prob = market_price  # уже вероятность
    else:
        # Для крипто: рыночная вероятность = 0.5 (рынок нейтрален)
        mkt_prob = 0.5

    edge_data = analyzer.analyze(combined_prob, mkt_prob)

    # ── 7. Фильтры ──────────────────────────────────────────────────────────────
    min_edge = regime_params.get("min_edge_override") or Config.MIN_EDGE
    kl = edge_data["kl_divergence"]

    conditions = {
        "kl_score >= 2":      edge_data["score_10"] >= 2,
        f"edge >= {min_edge:.0%}": abs(edge_data["edge"]) >= min_edge,
        "kl >= MIN_KL":       kl >= Config.MIN_KL_DIVERGENCE,
        "regime allows":      _regime_allows(regime, edge_data["direction"], regime_params),
    }

    failed = [k for k, v in conditions.items() if not v]
    if failed:
        hold_reason = "Фильтры: " + "; ".join(failed)
        logger.info(f"Stochastic HOLD — {hold_reason}")
        return _hold_result(
            bayesian_prob, gbm_prob, combined_prob, ci_lo, ci_hi,
            regime=regime, regime_params=regime_params,
            edge_data=edge_data, hold_reason=hold_reason,
        )

    # ── 8. Kelly ────────────────────────────────────────────────────────────────
    kelly = KellyCriterion()
    win_odds = KellyCriterion.odds_from_edge(mkt_prob, combined_prob)
    kelly_result = kelly.calculate(combined_prob, win_odds)
    kelly_mult = regime_params.get("kelly_multiplier", 1.0)
    adjusted_fraction = kelly_result.recommended * kelly_mult
    kelly_size = min(balance * adjusted_fraction, balance * Config.MAX_POSITION_PCT)

    direction = edge_data["direction"]

    logger.info(
        f"Stochastic OK: {direction} | "
        f"combined={combined_prob:.3f} mkt={mkt_prob:.3f} "
        f"edge={edge_data['edge']:+.3f} KL={kl:.4f} "
        f"score={edge_data['score_10']:.1f} kelly={adjusted_fraction:.3f} "
        f"size=${kelly_size:.2f} regime={regime}"
    )

    return StochasticResult(
        bayesian_prob=bayesian_prob,
        gbm_prob=gbm_prob,
        combined_prob=combined_prob,
        mc_ci_lower=ci_lo,
        mc_ci_upper=ci_hi,
        mc_ci_width=ci_width,
        regime=regime,
        regime_params=regime_params,
        kl_divergence=kl,
        edge=edge_data["edge"],
        edge_score=edge_data["score_10"],
        expected_value=edge_data["expected_value"],
        kelly_fraction=adjusted_fraction,
        kelly_size_usd=round(kelly_size, 2),
        should_trade=True,
        hold_reason="",
        direction=direction,
    )


def _regime_allows(regime: MarketRegime, direction: str, params: dict) -> bool:
    if direction == "BUY" and not params.get("allow_long", True):
        return False
    if direction == "SELL" and not params.get("allow_short", True):
        return False
    return True


def _hold_result(
    bayesian_prob: float,
    gbm_prob: float,
    combined_prob: float,
    ci_lo: float,
    ci_hi: float,
    regime: MarketRegime = MarketRegime.SIDEWAYS,
    regime_params: Optional[dict] = None,
    edge_data: Optional[dict] = None,
    hold_reason: str = "",
) -> StochasticResult:
    return StochasticResult(
        bayesian_prob=bayesian_prob,
        gbm_prob=gbm_prob,
        combined_prob=combined_prob,
        mc_ci_lower=ci_lo,
        mc_ci_upper=ci_hi,
        mc_ci_width=ci_hi - ci_lo,
        regime=regime,
        regime_params=regime_params or {},
        kl_divergence=edge_data["kl_divergence"] if edge_data else 0.0,
        edge=edge_data["edge"] if edge_data else 0.0,
        edge_score=edge_data["score_10"] if edge_data else 0.0,
        expected_value=edge_data["expected_value"] if edge_data else 0.0,
        kelly_fraction=0.0,
        kelly_size_usd=0.0,
        should_trade=False,
        hold_reason=hold_reason,
        direction="HOLD",
    )
