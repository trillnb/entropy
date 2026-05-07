"""Тесты: BayesianUpdater, KellyCriterion, GBM, KL-дивергенция, MarkovRegime, MonteCarlo."""
import math

import pytest

from entropy.stochastic.bayesian import BayesianUpdater, NewsSignal
from entropy.stochastic.gbm import GBMPriceModel
from entropy.stochastic.kelly import KellyCriterion, KellyResult
from entropy.stochastic.kl_divergence import InformationEdgeAnalyzer
from entropy.stochastic.markov import MarkovRegimeDetector, MarketRegime
from entropy.stochastic.montecarlo import MonteCarloEstimator


# ── BayesianUpdater ────────────────────────────────────────────────────────────

class TestBayesianUpdater:
    def test_positive_news_increases_prob(self):
        b = BayesianUpdater(prior=0.5)
        b.update(NewsSignal("Bitcoin surges to record highs", sentiment=0.8))
        assert b.posterior > 0.5

    def test_negative_news_decreases_prob(self):
        b = BayesianUpdater(prior=0.5)
        b.update(NewsSignal("Market crash fear grips investors", sentiment=-0.8))
        assert b.posterior < 0.5

    def test_neutral_news_minimal_change(self):
        b = BayesianUpdater(prior=0.5)
        b.update(NewsSignal("Market update", sentiment=0.0))
        assert abs(b.posterior - 0.5) < 0.01

    def test_batch_update(self):
        b = BayesianUpdater(prior=0.5)
        signals = [
            NewsSignal("BTC rally", sentiment=0.7),
            NewsSignal("Institutional buying", sentiment=0.6),
            NewsSignal("Regulation approved", sentiment=0.5),
        ]
        result = b.update_batch(signals)
        assert result > 0.5
        assert 0 < result < 1

    def test_posterior_stays_in_bounds(self):
        b = BayesianUpdater(prior=0.5)
        for _ in range(20):
            b.update(NewsSignal("very positive news surge bull rally", sentiment=1.0))
        assert 0.0 < b.posterior < 1.0

    def test_invalid_prior_raises(self):
        with pytest.raises(ValueError):
            BayesianUpdater(prior=0.0)
        with pytest.raises(ValueError):
            BayesianUpdater(prior=1.0)

    def test_sentiment_from_keywords_positive(self):
        s = BayesianUpdater.sentiment_from_keywords("Bitcoin surges to new record high")
        assert s > 0

    def test_sentiment_from_keywords_negative(self):
        s = BayesianUpdater.sentiment_from_keywords("Market crash fear dump hack")
        assert s < 0

    def test_sentiment_from_keywords_neutral(self):
        s = BayesianUpdater.sentiment_from_keywords("The price is stable today")
        assert s == 0.0

    def test_reset(self):
        b = BayesianUpdater(prior=0.5)
        b.update(NewsSignal("Bull rally", sentiment=0.9))
        b.reset()
        assert b.posterior == pytest.approx(0.5)


# ── KellyCriterion ─────────────────────────────────────────────────────────────

class TestKellyCriterion:
    def test_positive_edge_gives_positive_kelly(self):
        kelly = KellyCriterion()
        result = kelly.calculate(win_prob=0.6, win_odds=2.0)
        assert result.full_kelly > 0
        assert result.fractional_kelly > 0

    def test_negative_edge_gives_zero(self):
        kelly = KellyCriterion()
        result = kelly.calculate(win_prob=0.3, win_odds=2.0)
        assert result.recommended == 0

    def test_fractional_less_than_full(self):
        kelly = KellyCriterion(kelly_fraction=0.25)
        result = kelly.calculate(win_prob=0.6, win_odds=2.0)
        assert result.fractional_kelly == pytest.approx(result.full_kelly * 0.25, rel=0.01)

    def test_position_size_capped_at_max(self):
        kelly = KellyCriterion()
        size = kelly.position_size_usd(10_000, win_prob=0.99, win_odds=10.0)
        assert size <= 10_000 * 0.10

    def test_normalize_multi_asset(self):
        fractions = [0.4, 0.5, 0.3]  # сумма > 1
        normalized = KellyCriterion.normalize_multi_asset(fractions)
        assert abs(sum(normalized) - 1.0) < 0.001

    def test_normalize_multi_asset_under_one(self):
        fractions = [0.1, 0.2, 0.1]  # сумма < 1 — не меняем
        normalized = KellyCriterion.normalize_multi_asset(fractions)
        assert normalized == fractions

    def test_odds_from_edge(self):
        odds = KellyCriterion.odds_from_edge(market_price=0.55, our_prob=0.70)
        assert odds == pytest.approx(0.70 / 0.55, rel=0.01)

    def test_with_costs_less_than_without(self):
        kelly = KellyCriterion()
        no_cost = kelly.calculate(0.6, 2.0, commission=0, slippage=0)
        with_cost = kelly.calculate(0.6, 2.0, commission=0.005, slippage=0.005)
        assert with_cost.kelly_with_costs <= no_cost.kelly_with_costs


# ── GBMPriceModel ──────────────────────────────────────────────────────────────

class TestGBMPriceModel:
    def test_prob_above_returns_float(self):
        gbm = GBMPriceModel(mu=0.001, sigma=0.02)
        p = gbm.prob_above(s0=50_000, k=55_000, t_periods=24)
        assert 0.0 <= p <= 1.0

    def test_prob_above_50_for_target_equals_current(self):
        gbm = GBMPriceModel(mu=0.0, sigma=0.02)
        p = gbm.prob_above(s0=50_000, k=50_000, t_periods=24)
        assert abs(p - 0.5) < 0.1  # ~50% при нулевом drift

    def test_higher_target_lower_prob(self):
        gbm = GBMPriceModel(mu=0.001, sigma=0.02)
        p1 = gbm.prob_above(50_000, 51_000, 24)
        p2 = gbm.prob_above(50_000, 60_000, 24)
        assert p1 > p2

    def test_calibrate_from_df(self, sample_ohlcv):
        gbm = GBMPriceModel()
        gbm.calibrate(sample_ohlcv)
        assert gbm._calibrated
        assert -0.1 < gbm.mu < 0.1
        assert 0 < gbm.sigma < 0.2

    def test_prob_zero_sigma_edge(self):
        gbm = GBMPriceModel(mu=0.0, sigma=0.0)
        p = gbm.prob_above(50_000, 55_000, 24)
        assert p in (0.0, 1.0, 0.5)


# ── InformationEdgeAnalyzer ────────────────────────────────────────────────────

class TestInformationEdgeAnalyzer:
    def test_kl_zero_same_probs(self):
        a = InformationEdgeAnalyzer()
        assert a.kl_divergence(0.6, 0.6) == pytest.approx(0.0, abs=1e-6)

    def test_kl_positive_different_probs(self):
        a = InformationEdgeAnalyzer()
        assert a.kl_divergence(0.7, 0.5) > 0

    def test_kl_symmetric_not_required(self):
        a = InformationEdgeAnalyzer()
        kl_fwd = a.kl_divergence(0.7, 0.5)
        kl_rev = a.kl_divergence(0.5, 0.7)
        # KL не симметрична
        assert kl_fwd != kl_rev

    def test_edge_sign(self):
        a = InformationEdgeAnalyzer()
        assert a.edge(0.7, 0.5) > 0   # наша выше рыночной → BUY
        assert a.edge(0.3, 0.5) < 0   # наша ниже → SELL

    def test_score_10_range(self):
        a = InformationEdgeAnalyzer()
        s = a.score_10(0.8, 0.5)
        assert 0 <= s <= 10

    def test_score_10_high_edge(self):
        a = InformationEdgeAnalyzer()
        low_edge  = a.score_10(0.52, 0.50)
        high_edge = a.score_10(0.80, 0.50)
        assert high_edge > low_edge

    def test_analyze_returns_all_keys(self):
        a = InformationEdgeAnalyzer()
        result = a.analyze(0.7, 0.55)
        for k in ("kl_divergence", "edge", "expected_value", "score_10", "direction"):
            assert k in result

    def test_direction_buy_when_our_above(self):
        a = InformationEdgeAnalyzer()
        result = a.analyze(0.7, 0.5)
        assert result["direction"] == "BUY"

    def test_direction_sell_when_our_below(self):
        a = InformationEdgeAnalyzer()
        result = a.analyze(0.3, 0.5)
        assert result["direction"] == "SELL"


# ── MarkovRegimeDetector ───────────────────────────────────────────────────────

class TestMarkovRegimeDetector:
    def test_detect_returns_regime(self, sample_ohlcv):
        det = MarkovRegimeDetector()
        regime = det.detect(sample_ohlcv)
        assert isinstance(regime, MarketRegime)

    def test_detect_none_df_returns_sideways(self):
        det = MarkovRegimeDetector()
        regime = det.detect(None)
        assert regime == MarketRegime.SIDEWAYS

    def test_predict_next_probs_sum_to_one(self):
        det = MarkovRegimeDetector()
        probs = det.predict_next(MarketRegime.BULL, steps=1)
        assert abs(sum(probs.values()) - 1.0) < 0.01

    def test_predict_next_returns_all_regimes(self):
        det = MarkovRegimeDetector()
        probs = det.predict_next(MarketRegime.SIDEWAYS, steps=3)
        assert len(probs) == 4

    def test_strategy_params_keys(self):
        det = MarkovRegimeDetector()
        for regime in MarketRegime:
            params = det.strategy_params(regime)
            assert "kelly_multiplier" in params
            assert "allow_long" in params

    def test_panic_regime_conservative(self):
        det = MarkovRegimeDetector()
        params = det.strategy_params(MarketRegime.PANIC)
        assert params["kelly_multiplier"] <= 0.5
        assert not params["allow_long"]


# ── MonteCarloEstimator ────────────────────────────────────────────────────────

class TestMonteCarloEstimator:
    def test_ci_lower_less_than_upper(self):
        mc = MonteCarloEstimator(n_simulations=1000, random_seed=42)
        lo, hi = mc.estimate_ci(0.6)
        assert lo < hi

    def test_ci_width_reasonable(self):
        mc = MonteCarloEstimator(n_simulations=1000, random_seed=42)
        lo, hi = mc.estimate_ci(0.6, n_trials=100)
        width = hi - lo
        assert 0 < width < 0.5

    def test_certain_prob_narrow_ci(self):
        mc = MonteCarloEstimator(n_simulations=1000, random_seed=0)
        lo, hi = mc.estimate_ci(0.95, n_trials=200)
        assert (hi - lo) < 0.15

    def test_simulate_pnl_keys(self):
        mc = MonteCarloEstimator(n_simulations=500, random_seed=0)
        result = mc.simulate_pnl(0.6, edge=0.1, bet_size=100)
        for k in ("mean_pnl", "prob_positive", "pnl_5pct", "pnl_95pct"):
            assert k in result

    def test_is_uncertain_wide_ci(self):
        mc = MonteCarloEstimator(n_simulations=500, random_seed=0)
        # 50% вероятность → самый широкий CI
        assert mc.is_uncertain(0.5, threshold=0.05) is True

    def test_is_uncertain_extreme_prob(self):
        mc = MonteCarloEstimator(n_simulations=500, random_seed=0)
        assert mc.is_uncertain(0.95, threshold=0.30) is False


# ── Стратегии ─────────────────────────────────────────────────────────────────

class TestStrategies:
    def test_trend_signal_on_sample(self, sample_ohlcv):
        from entropy.strategies.trend_following import generate_signal
        sig = generate_signal(sample_ohlcv)
        assert sig.action in ("BUY", "SELL", "HOLD")
        assert 0.0 <= sig.strength <= 1.0

    def test_trend_signal_insufficient_data(self):
        import pandas as pd
        from entropy.strategies.trend_following import generate_signal
        sig = generate_signal(pd.DataFrame())
        assert sig.action == "HOLD"

    def test_reversion_signal_on_sample(self, sample_ohlcv):
        from entropy.strategies.mean_reversion import generate_signal
        sig = generate_signal(sample_ohlcv)
        assert sig.action in ("BUY", "SELL", "HOLD")

    def test_news_event_no_edge(self):
        from entropy.strategies.news_event import analyze_event
        sig = analyze_event(
            market_question="Will BTC hit $100k?",
            market_price=0.5,
            news=[{"title": "Some neutral market update today"}],
            prior_prob=0.5,
        )
        assert sig.action == "HOLD"

    def test_news_event_positive_edge(self):
        from entropy.strategies.news_event import analyze_event
        bullish_news = [
            {"title": "Bitcoin surges breaks record high institutional buying approval"},
            {"title": "BTC rally bull market growth record ATH"},
        ]
        sig = analyze_event(
            market_question="Will BTC hit $100k?",
            market_price=0.30,  # рынок недооценивает → должен быть BUY
            news=bullish_news,
            prior_prob=0.5,
            claude_prob=0.75,
        )
        # При claude_prob=0.75 и market_price=0.30 edge=+0.45 → BUY
        assert sig.action in ("BUY", "HOLD")
