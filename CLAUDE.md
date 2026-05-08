# CLAUDE.md — Entropy Codebase Guide

Этот файл описывает кодовую базу для будущих сессий с Claude Code.
Читай его перед тем как начинать работу над проектом.

---

## Что такое Entropy

Автономный AI-трейдинг агент на prediction markets (Polymarket, Kalshi) и криптобиржах.
Использует Claude (Anthropic) как аналитический движок + стохастические методы для поиска edge.

**Текущий статус:** Phase 1 code-complete, Phase 2 code-complete. Ожидаем API ключи для запуска.

---

## Структура репозитория

```
entropy/
├── main.py                     # Точка входа, главный цикл
├── config.py                   # Все параметры, включая strategy registry
├── Makefile                    # make test / make run / make docker-up
├── .env.example                # Шаблон переменных окружения
│
├── entropy/                    # Основной пакет
│   ├── brain/                  # Claude-аналитика (двухслойная)
│   │   ├── screener.py         # Слой 1: быстрый ML-фильтр ≤100ms
│   │   ├── claude_agent.py     # Слой 2: Claude API (Opus для анализа)
│   │   ├── pipeline.py         # run_decision_pipeline() — объединяет оба слоя
│   │   └── prompts.py          # Все промпты в одном месте
│   │
│   ├── data/                   # Сбор данных
│   │   ├── market.py           # OHLCV + индикаторы; MockMarketDataFetcher при нет ключа
│   │   ├── news.py             # CryptoPanic + NewsAPI параллельно
│   │   ├── sentiment.py        # Fear & Greed Index
│   │   ├── macro.py            # FRED API (Phase 2): ставка ФРС, CPI, трежерис
│   │   └── onchain.py          # Polymarket markets + Polygonscan (Phase 3)
│   │
│   ├── stochastic/             # Математическое ядро (все 6 модулей готовы)
│   │   ├── bayesian.py         # BayesianUpdater: posterior из новостей
│   │   ├── montecarlo.py       # MonteCarloEstimator: 5000 симуляций, CI 90%
│   │   ├── kelly.py            # KellyCriterion: 4 версии (simple/fractional/costs/multi)
│   │   ├── markov.py           # MarkovRegimeDetector: bull/bear/sideways/panic
│   │   ├── gbm.py              # GBMPriceModel: P(S_T > K), автокалибровка
│   │   ├── kl_divergence.py    # InformationEdgeAnalyzer: KL, EV, score 0-10
│   │   └── pipeline.py         # stochastic_decision_pipeline() — 8 шагов
│   │
│   ├── strategies/             # Торговые стратегии
│   │   ├── trend_following.py  # S1: EMA50/200 + RSI + MACD (Phase 1, включена)
│   │   ├── mean_reversion.py   # S2: RSI + Bollinger Bands (Phase 1, включена)
│   │   ├── news_event.py       # S3: Байес + KL edge на Polymarket (Phase 1, включена)
│   │   ├── latency_arbitrage.py # S4: GBM vs Polymarket, TTL 500ms (Phase 2)
│   │   ├── drawdown_accumulation.py # S5: DCA на -15/-25/-40% просадке (Phase 2)
│   │   ├── cross_platform_arb.py # S6: Polymarket ↔ Kalshi арбитраж (Phase 3)
│   │   └── copy_trading.py     # S7: копирование топ-кошельков on-chain (Phase 3)
│   │
│   ├── execution/              # Исполнение ордеров
│   │   ├── paper_trader.py     # PaperTrader — симулятор; pos_id через счётчик (не timestamp!)
│   │   ├── polymarket.py       # Polymarket CLOB API
│   │   ├── kalshi.py           # Kalshi Trading API v2 (Phase 2)
│   │   ├── crypto.py           # ccxt wrapper: Bybit/MEXC/Binance + slippage защита
│   │   └── state.py            # save_state/load_state через state.json (атомарно через tmp)
│   │
│   ├── risk/
│   │   ├── guard.py            # RiskGuard + circuit breaker; resume() только вручную
│   │   ├── position_sizing.py  # fixed_risk_size, kelly_size, blend_sizes
│   │   └── portfolio.py        # EntropyPortfolioManager: мульти-стратегийный учёт
│   │
│   ├── defi/
│   │   └── yield_manager.py    # Aave V3 Polygon (Phase 3); включается DEFI_ENABLED=true
│   │
│   ├── learning/
│   │   └── learner.py          # EntropyLearner: Brier score, калибровка, промпт-suggestion
│   │
│   ├── monitoring/
│   │   ├── telegram_bot.py     # Алерты + TelegramCommandListener (все 6 команд Phase 2)
│   │   ├── reporter.py         # Дневной, недельный, калибровочный отчёты
│   │   ├── metrics.py          # sharpe_ratio, max_drawdown, summary()
│   │   ├── metrics_exporter.py # Prometheus text format на :9090/metrics
│   │   └── health.py           # GET /health → JSON на :8080
│   │
│   └── db.py                   # SQLite: decisions, portfolio_snapshots, calibration_log
│
├── backtest/
│   ├── run_backtest.py         # --strategy trend|reversion|drawdown; авто mock без ключей
│   └── walk_forward.py         # 5 фолдов; count_from для правильного OOS
│
├── tests/                      # 176 тестов, все зелёные
│   ├── conftest.py             # GBM-фикстуры (не random walk!)
│   ├── test_stochastic.py      # Bayesian, Kelly, GBM, KL, Monte Carlo
│   ├── test_risk.py            # RiskGuard, position sizing
│   ├── test_execution.py       # PaperTrader
│   ├── test_metrics.py         # Sharpe, Drawdown, summary
│   ├── test_strategies_phase2.py # S4, S5, S6, S7
│   ├── test_portfolio_macro.py # Portfolio, macro_regime_signal, Prometheus
│   └── test_phase2_infra.py    # Kalshi/crypto paper, Telegram formatters, health, DeFi
│
└── infra/
    ├── prometheus.yml          # Scrape config: entropy:9090/metrics
    └── grafana/provisioning/   # Auto-provisioning datasource + dashboard
        └── dashboards/entropy.json  # 15 панелей: equity curve, win rate, drawdown...
```

---

## Ключевые архитектурные решения

### MockMarketDataFetcher автоматически при отсутствии ключа
```python
# entropy/data/market.py
def get_market_fetcher():
    if Config.BYBIT_API_KEY:
        return MarketDataFetcher()
    return MockMarketDataFetcher()  # GBM с sigma=60% annual, seed=42
```
Бэктест и тесты работают без ключей автоматически.

### pos_id в PaperTrader — счётчик, не timestamp
```python
# entropy/execution/paper_trader.py
self._pos_counter += 1
pos_id = f"{symbol}_{self._pos_counter}"
```
**Почему:** в бэктесте несколько позиций открываются в одну секунду — timestamp давал одинаковые ID и позиции перезаписывали друг друга. Это был критический баг, обнаруженный при тестировании.

### Sharpe считается из equity curve, не из trade returns
```python
# entropy/monitoring/metrics.py — summary()
if equity_curve and len(equity_curve) > 2:
    returns = list(np.diff(eq) / eq[:-1])  # hourly returns
else:
    returns = [t.get("pnl_pct", 0) for t in trades]
```
**Почему:** при одинаковых сделках std → 0, Sharpe → ∞. Equity curve даёт реалистичные значения.

### guard.position_close() синхронизируется со stop-loss
```python
# backtest/run_backtest.py — _run_on_df()
open_before = len(trader.positions)
trader.check_stops({symbol: price})
for _ in range(open_before - len(trader.positions)):
    guard.position_close()
```
**Почему:** PaperTrader.check_stops() закрывает позиции напрямую, минуя RiskGuard. Без этого guard думал что позиции вечно открыты и блокировал новые входы.

### Walk-forward: прогрев через count_from, не отдельный split
```python
# backtest/walk_forward.py
_run_on_df(fold_df, trader, guard, equity, strategy, count_from=split)
```
**Почему:** тест-фолд 120 свечей < 210 (минимум для EMA200) → 0 сделок в каждом фолде.

### Strategy registry через Config (не правка кода)
```python
# config.py
STRATEGY_TREND_FOLLOWING = os.getenv("STRATEGY_TREND_FOLLOWING", "true").lower() == "true"
STRATEGY_LATENCY_ARB     = os.getenv("STRATEGY_LATENCY_ARB", "false").lower() == "true"
```

---

## Правила фильтрации сигналов (все должны быть True)

```python
# stochastic/pipeline.py
kl_score >= 2
edge >= Config.MIN_EDGE (8%)
mc_ci_width <= 0.30
claude_confidence >= Config.MIN_CONFIDENCE (70%)
regime != PANIC or edge > 15%
risk_guard.can_trade()
volume > volume_sma
```

---

## Что не трогать без веской причины

| Что | Почему |
|-----|--------|
| `pos_id` в `PaperTrader` | timestamp-based ID → коллизии в бэктесте |
| `guard.position_close()` после `check_stops()` | иначе guard блокирует новые входы |
| `summary()` использует equity curve для Sharpe | trade-based Sharpe нереалистичен |
| `count_from` в walk-forward | без него 0 сделок в OOS |
| `MockMarketDataFetcher` использует GBM | random walk вызывал фантомные circuit breaker'ы |

---

## Быстрый старт

```bash
# Тесты (без ключей)
make test

# Бэктест (без ключей, mock данные)
make backtest

# Запуск (нужен ANTHROPIC_API_KEY в .env)
cp .env.example .env && nano .env
make run

# Полный стек с Grafana
make docker-up
# → http://localhost:3000 (admin / entropy_admin)
```

---

## API ключи (обязательные для запуска)

| Ключ | Где взять | Обязательно |
|------|-----------|-------------|
| `ANTHROPIC_API_KEY` | console.anthropic.com | Да |
| `TELEGRAM_BOT_TOKEN` | @BotFather | Для алертов |
| `TELEGRAM_OWNER_CHAT_ID` | @userinfobot | Для команд |
| `BYBIT_API_KEY` (read-only) | bybit.com → API | Для реальных данных |
| `CRYPTOPANIC_API_KEY` | cryptopanic.com/developers | Для новостей |

Без ключей система запускается в mock-режиме (синтетические данные GBM).

---

## Фазы разработки

| Фаза | Статус | Критерий |
|------|--------|---------|
| Phase 0: Скелет | ✅ Готово | — |
| Phase 1: Stochastic + Paper Trading | ✅ Код готов | 30 дней, Sharpe > 1.0, WR > 52% |
| Phase 2: Small Live | ✅ Код готов | 2 месяца, Sharpe > 1.5, +20% капитала |
| Phase 3: Full Live | Частично | Calmar > 1.5 |
| Phase 4: Монетизация | Не начата | 6 месяцев стабильной работы |

**Следующий шаг:** получить API ключи → `make run` → 30 дней paper trading.
