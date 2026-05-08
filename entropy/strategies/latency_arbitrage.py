"""
Стратегия S4: Latency Arbitrage (Phase 2).

Идея: Polymarket обновляет котировки медленнее, чем движется рынок крипты.
Когда цена BTC резко меняется, рынки типа "BTC > $X к дате" ещё не
отреагировали — мы торгуем этот разрыв в течение 500ms.

Требования к инфраструктуре (Phase 2):
  - WebSocket подключение к Bybit для real-time цены
  - WebSocket подключение к Polymarket CLOB
  - VPS с пингом < 30ms до Polygon RPC
  - Быстрый VPS в Frankfurt / Amsterdam
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from loguru import logger


@dataclass
class LatencySignal:
    action: str           # BUY_YES | BUY_NO | HOLD
    market_id: str
    market_question: str
    polymarket_price: float   # текущая котировка на Polymarket
    fair_price: float         # наша оценка справедливой цены
    edge: float               # разница
    confidence: float         # 0..1
    reason: str
    expires_ms: int = 500     # сигнал протухает через 500ms
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    )


class LatencyArbitrageStrategy:
    """
    S4: Latency Arbitrage между Polymarket и крипто-биржами.

    Алгоритм:
    1. Получаем real-time цену BTC/ETH через WebSocket (Bybit)
    2. Получаем текущие котировки Polymarket для ценовых рынков
    3. Считаем справедливую вероятность по GBM: P(BTC > K at T)
    4. Если |polymarket_price - fair_price| > MIN_EDGE → торгуем
    5. Весь цикл должен укладываться в 500ms
    """

    MIN_EDGE = 0.06          # минимальный edge для входа (ниже чем у S3 — скорость важнее)
    MAX_POSITION_PCT = 0.05  # 5% баланса — маленькие позиции, высокая частота
    SIGNAL_TTL_MS = 500      # сигнал устаревает через 500ms

    def __init__(self):
        self._last_crypto_price: dict[str, float] = {}  # symbol → price
        self._last_price_ts: dict[str, float] = {}      # symbol → timestamp_ms

    def on_price_update(self, symbol: str, price: float, ts_ms: float):
        """Вызывается при каждом тике из WebSocket."""
        self._last_crypto_price[symbol] = price
        self._last_price_ts[symbol] = ts_ms

    def get_price_age_ms(self, symbol: str) -> float:
        """Возраст последней цены в миллисекундах."""
        if symbol not in self._last_price_ts:
            return float("inf")
        now_ms = datetime.now(timezone.utc).timestamp() * 1000
        return now_ms - self._last_price_ts[symbol]

    def evaluate_market(
        self,
        market_id: str,
        market_question: str,
        polymarket_price: float,
        strike_price: float,
        crypto_symbol: str,
        days_to_expiry: float,
        annual_vol: float = 0.80,
    ) -> LatencySignal:
        """
        Оцениваем один prediction market на наличие latency edge.

        Args:
            market_id: ID рынка Polymarket
            market_question: текст вопроса
            polymarket_price: текущая цена YES на Polymarket (0..1)
            strike_price: целевой уровень цены (напр., 100_000 для BTC > $100k)
            crypto_symbol: тикер (напр., "BTC/USDT")
            days_to_expiry: дней до экспирации рынка
            annual_vol: годовая волатильность актива
        """
        age_ms = self.get_price_age_ms(crypto_symbol)
        if age_ms > self.SIGNAL_TTL_MS:
            return LatencySignal(
                "HOLD", market_id, market_question,
                polymarket_price, polymarket_price, 0.0, 0.0,
                f"Цена {crypto_symbol} устарела ({age_ms:.0f}ms > {self.SIGNAL_TTL_MS}ms)",
            )

        spot = self._last_crypto_price.get(crypto_symbol)
        if spot is None:
            return LatencySignal(
                "HOLD", market_id, market_question,
                polymarket_price, polymarket_price, 0.0, 0.0,
                f"Нет цены {crypto_symbol}",
            )

        fair_price = self._gbm_probability(spot, strike_price, days_to_expiry, annual_vol)
        edge = fair_price - polymarket_price

        if abs(edge) < self.MIN_EDGE:
            return LatencySignal(
                "HOLD", market_id, market_question,
                polymarket_price, fair_price, edge, 0.0,
                f"Edge {edge:+.1%} < MIN_EDGE {self.MIN_EDGE:.1%}",
            )

        # Уверенность растёт с edge и падает с возрастом цены
        confidence = min(1.0, abs(edge) / 0.20) * (1 - age_ms / self.SIGNAL_TTL_MS)

        if edge > 0:
            action = "BUY_YES"
            reason = (
                f"Latency arb: spot={spot:.0f} > strike={strike_price:.0f} недооценён. "
                f"Fair={fair_price:.1%} vs Poly={polymarket_price:.1%} "
                f"edge={edge:+.1%} age={age_ms:.0f}ms"
            )
        else:
            action = "BUY_NO"
            reason = (
                f"Latency arb: spot={spot:.0f} < strike={strike_price:.0f} переоценён. "
                f"Fair={fair_price:.1%} vs Poly={polymarket_price:.1%} "
                f"edge={edge:+.1%} age={age_ms:.0f}ms"
            )

        logger.info(f"LatencyArb {action}: {reason}")
        return LatencySignal(
            action, market_id, market_question,
            polymarket_price, fair_price, edge, confidence, reason,
        )

    @staticmethod
    def _gbm_probability(
        spot: float,
        strike: float,
        days: float,
        annual_vol: float,
    ) -> float:
        """
        P(S_T > K) по GBM: аналитическая формула без симуляций.
        Используем log-normal распределение.
        """
        import math
        if days <= 0 or spot <= 0 or strike <= 0:
            return 1.0 if spot > strike else 0.0
        T = days / 365.0
        sigma_sqrt_T = annual_vol * math.sqrt(T)
        if sigma_sqrt_T == 0:
            return 1.0 if spot > strike else 0.0
        d2 = (math.log(spot / strike) - 0.5 * annual_vol ** 2 * T) / sigma_sqrt_T
        return _norm_cdf(d2)

    def is_stale(self, symbol: str) -> bool:
        return self.get_price_age_ms(symbol) > self.SIGNAL_TTL_MS


def _norm_cdf(x: float) -> float:
    """Аппроксимация CDF нормального распределения."""
    import math
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))
