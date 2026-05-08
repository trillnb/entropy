# Entropy — AI Trading Agent

Автономный AI-трейдинг агент на prediction markets (Polymarket, Kalshi) и криптобиржах. Использует Claude (Anthropic) как аналитический движок в связке со стохастическими методами для поиска информационного преимущества (edge) над рынком.

> Название от информационной энтропии Клода Шеннона (1948). Рынок — хаос. Entropy измеряет этот хаос и находит в нём порядок.

---

## Прогресс разработки

### Phase 0: Фундамент — ЗАВЕРШЕНА ✅

**Цель:** рабочий скелет системы.

| Задача | Статус |
|--------|--------|
| Структура проекта, config.py | ✅ |
| Data Layer: OHLCV + технические индикаторы | ✅ |
| Новостной pipeline (CryptoPanic + NewsAPI) | ✅ |
| Fear & Greed Index | ✅ |
| On-chain данные (заглушка, Phase 3) | ✅ |
| Brain Layer: Screener + Claude Agent | ✅ |
| Risk Guard: position sizing + stop-loss + circuit breaker | ✅ |
| Paper Trader: симулятор с полным учётом сделок | ✅ |
| state.json: сохранение состояния между перезапусками | ✅ |
| Monitoring: Telegram-алерты, metrics, reporter | ✅ |
| Логирование через loguru | ✅ |
| Docker-compose + Dockerfile | ✅ |

---

### Phase 1: Stochastic Engine + Paper Trading — ЗАВЕРШЕНА ✅

**Цель:** математическое ядро + первые реальные тесты.

| Задача | Статус |
|--------|--------|
| BayesianUpdater: keyword-сентимент + posterior из новостей | ✅ |
| MonteCarloEstimator: 5000 симуляций, CI 90% | ✅ |
| KellyCriterion: simple / fractional / with-costs / multi-asset | ✅ |
| MarkovRegimeDetector: 4 режима (bull/bear/sideways/panic) | ✅ |
| GBMPriceModel: аналитический P(S_T > K), автокалибровка | ✅ |
| InformationEdgeAnalyzer: KL-дивергенция, EV, score 0–10 | ✅ |
| stochastic_decision_pipeline(): 8-шаговый pipeline | ✅ |
| Стратегия S1 — Trend Following (EMA50/200 + RSI + MACD) | ✅ |
| Стратегия S2 — Mean Reversion (RSI extremes + Bollinger Bands) | ✅ |
| Стратегия S3 — News-Based Event Trading (Байес + KL edge) | ✅ |
| SQLite schema: decisions / portfolio_snapshots / calibration_log | ✅ |
| save_decision() / update_outcome() | ✅ |
| Self-learning: CalibrationAnalyzer, Brier score, топ-ошибок | ✅ |
| Self-learning: автогенерация улучшений для промпта | ✅ |
| Бэктест: run_backtest.py (in/out-of-sample) | ✅ |
| Walk-forward validation (5 фолдов) | ✅ |
| Тесты: 78/78 green (покрытие stochastic/ и risk/) | ✅ |

**Критерий завершения Phase 1 (30-дневный paper trading):** ⏳ в процессе

| Метрика | Цель | Статус |
|---------|------|--------|
| Win Rate | > 52% на 100+ сделках | ⏳ |
| Sharpe Ratio | > 1.0 | ⏳ |
| Uptime | 30 дней без падений | ⏳ |

---

### Phase 2: Small Live ($200–500) — КОД ГОТОВ, LIVE НЕ НАЧАТ

**Цель:** реальные деньги, малый риск.

| Задача | Статус |
|--------|--------|
| Реальный Polymarket аккаунт + USDC | ⬜ |
| Kalshi API (kalshi.py) | ✅ |
| Стратегия S4 — Latency Arbitrage (WebSocket + быстрый VPS) | ✅ |
| Стратегия S5 — Drawdown Accumulation | ✅ |
| EntropyPortfolioManager (несколько агентов) | ✅ |
| Grafana dashboard: equity curve, win rate, P&L | ✅ |
| FRED API: макроэкономические данные | ✅ |
| Telegram-бот: /status, /positions, /stop, /resume, /report | ✅ |
| HTTP health endpoint GET /health | ✅ |
| CI/CD: GitHub Actions (тесты + бэктест на каждый push) | ✅ |

**Критерий завершения:** 2 месяца live, Sharpe > 1.5, Max DD < 15%, +20% к капиталу.

---

### Phase 3: Full Live + Extensions — КОД ЧАСТИЧНО ГОТОВ

| Задача | Статус |
|--------|--------|
| Капитал $2,000–5,000 | ⬜ |
| Cross-Platform Arbitrage (Polymarket ↔ Kalshi) | ✅ |
| Стратегия S7 — Copy-Trading (мониторинг топ-кошельков on-chain) | ✅ |
| DeFi Yield Manager: Aave V3 Polygon | ✅ |
| On-chain данные: Polygonscan API | ⬜ |
| A/B тест промптов Claude | ⬜ |

**Критерий завершения:** стабильная работа 3 месяца, Calmar > 1.5.

---

### Phase 4: Монетизация — НЕ НАЧАТА

| Задача | Статус |
|--------|--------|
| Telegram-канал с сигналами ($49–99/мес) | ⬜ |
| FastAPI с подпиской и webhook | ⬜ |
| Copy-trading смарт-контракт (performance fee 20%) | ⬜ |

---

## Архитектура

```
┌─────────────────────────────────────────────────────────────────┐
│                          ENTROPY                                 │
│                                                                  │
│  ┌──────────────┐    ┌──────────────┐    ┌────────────────────┐ │
│  │  DATA LAYER  │───▶│  STOCHASTIC  │───▶│   BRAIN LAYER      │ │
│  │              │    │  ENGINE      │    │                    │ │
│  │ • OHLCV      │    │ • Байес      │    │ [Screener]         │ │
│  │ • Order book │    │ • Монте-Карло│    │  ~50ms latency     │ │
│  │ • News       │    │ • GBM        │    │       ↓            │ │
│  │ • Sentiment  │    │ • Марков     │    │ [Claude Analyst]   │ │
│  │ • On-chain   │    │ • KL-div     │    │  ~1-2s latency     │ │
│  └──────────────┘    │ • Келли      │    │       ↓            │ │
│                      └──────────────┘    │ [Decision + Edge]  │ │
│                                          └────────────────────┘ │
│                                                   │              │
│  ┌──────────────┐    ┌──────────────┐    ┌────────▼───────────┐ │
│  │  MONITORING  │◀───│  RISK GUARD  │◀───│  EXECUTION LAYER   │ │
│  │              │    │              │    │                    │ │
│  │ • Telegram   │    │ • Position   │    │ • Polymarket CLOB  │ │
│  │ • Grafana    │    │   sizing     │    │ • Paper Trader     │ │
│  │ • Logs       │    │ • Stop-loss  │    │ • State save       │ │
│  │ • Reports    │    │ • Circuit    │    │ • DeFi yield       │ │
│  └──────────────┘    │   breaker    │    └────────────────────┘ │
│                      └──────────────┘                           │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │  SELF-LEARNING ENGINE                                     │   │
│  │  SQLite история → Brier score → улучшение промпта Claude  │   │
│  └──────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

## Структура репозитория

```
entropy/
├── config.py                   # Все параметры системы
├── main.py                     # Точка входа
├── requirements.txt
├── docker-compose.yml
├── Dockerfile
│
├── entropy/
│   ├── data/
│   │   ├── market.py           # OHLCV, order book, технические индикаторы
│   │   ├── news.py             # CryptoPanic + NewsAPI pipeline
│   │   ├── sentiment.py        # Fear & Greed Index
│   │   └── onchain.py          # Polygon/Polymarket данные
│   │
│   ├── stochastic/             # Математическое ядро (Phase 1 ✅)
│   │   ├── bayesian.py         # BayesianUpdater
│   │   ├── montecarlo.py       # MonteCarloEstimator (5000 симуляций)
│   │   ├── kelly.py            # KellyCriterion (4 версии)
│   │   ├── markov.py           # MarkovRegimeDetector (4 режима)
│   │   ├── gbm.py              # GBMPriceModel
│   │   ├── kl_divergence.py    # InformationEdgeAnalyzer
│   │   └── pipeline.py         # stochastic_decision_pipeline()
│   │
│   ├── brain/
│   │   ├── screener.py         # Слой 1: быстрый ML-фильтр (≤100ms)
│   │   ├── claude_agent.py     # Слой 2: Claude API (Opus для анализа)
│   │   ├── pipeline.py         # Объединяет оба слоя
│   │   └── prompts.py          # Все промпты в одном месте
│   │
│   ├── strategies/
│   │   ├── trend_following.py  # S1: EMA50/200 + RSI + MACD ✅
│   │   ├── mean_reversion.py   # S2: RSI + Bollinger Bands ✅
│   │   └── news_event.py       # S3: Байес + KL edge ✅
│   │
│   ├── execution/
│   │   ├── polymarket.py       # Polymarket CLOB API
│   │   ├── paper_trader.py     # Симулятор (Mode = paper)
│   │   └── state.py            # state.json save/load
│   │
│   ├── risk/
│   │   ├── guard.py            # RiskGuard + circuit breaker
│   │   ├── position_sizing.py  # Fixed Risk (2% баланса)
│   │   └── portfolio.py        # EntropyPortfolioManager
│   │
│   ├── defi/                   # Phase 3 — пока пусто
│   │
│   ├── learning/
│   │   └── learner.py          # CalibrationAnalyzer + промпт-улучшения
│   │
│   └── monitoring/
│       ├── telegram_bot.py     # Алерты + ежедневные отчёты
│       ├── metrics.py          # Sharpe, Sortino, Drawdown
│       └── reporter.py         # Ежедневные/еженедельные отчёты
│
├── backtest/
│   ├── run_backtest.py         # In/out-of-sample бэктест ✅
│   └── walk_forward.py         # Walk-forward, 5 фолдов ✅
│
└── tests/                      # 78/78 green ✅
    ├── test_stochastic.py
    ├── test_risk.py
    ├── test_execution.py
    ├── test_metrics.py
    └── conftest.py
```

## Быстрый старт

```bash
# Клонировать и установить зависимости
git clone <repo>
cd entropy
pip install -r requirements.txt

# Настроить окружение
cp .env.example .env
# Заполнить .env: ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN, ...

# Запустить в paper trading режиме
python main.py

# Или через Docker
docker-compose up -d

# Запустить тесты
pytest tests/ -v

# Бэктест
python backtest/run_backtest.py
python backtest/walk_forward.py
```

## Конфигурация (config.py)

| Параметр | Значение по умолчанию | Описание |
|----------|-----------------------|---------|
| `MODE` | `"paper"` | `"paper"` или `"live"` |
| `INITIAL_BALANCE_USD` | `2000` | Стартовый баланс |
| `MAX_POSITION_PCT` | `0.10` | Макс 10% в одну позицию |
| `RISK_PER_TRADE_PCT` | `0.02` | 2% риска на сделку |
| `KELLY_FRACTION` | `0.25` | Четверть Kelly |
| `MIN_EDGE` | `0.08` | Мин 8% edge для входа |
| `MIN_CONFIDENCE` | `0.70` | Мин 70% уверенность Claude |
| `MIN_KL_DIVERGENCE` | `0.05` | Мин KL-дивергенция |
| `MAX_DRAWDOWN_PCT` | `0.15` | Circuit breaker при -15% |
| `MAX_OPEN_POSITIONS` | `3` | Макс одновременных позиций |
| `CLAUDE_MODEL` | `claude-opus-4-7` | Модель для анализа |
| `CYCLE_INTERVAL_MINUTES` | `60` | Интервал основного цикла |

## Правила фильтрации сигналов

Система входит в позицию только при выполнении **всех** условий одновременно:

```
kl_score >= 2              — достаточный информационный edge
edge >= 8%                 — преимущество над рыночной ценой
ci_width <= 30%            — узкий доверительный интервал Monte Carlo
claude_confidence >= 70%   — уверенность Claude-аналитика
regime != PANIC or edge > 15%  — рыночный режим допускает торговлю
risk_guard.can_trade()     — circuit breaker не сработал
volume > volume_sma        — объём выше среднего
```

## Целевые метрики

| Фаза | Sharpe | Max DD | Win Rate | Calmar |
|------|--------|--------|----------|--------|
| Phase 1 (paper) | > 1.0 | < 15% | > 52% | — |
| Phase 2 (live $500) | > 1.5 | < 15% | > 55% | — |
| Phase 3 (live $2k+) | > 1.5 | < 20% | > 55% | > 1.5 |

## Безопасность

- Все API-ключи только в `.env`, никогда в коде
- Биржевые ключи: права **только** Trade + Read, без Withdraw
- Telegram-бот принимает команды только от `OWNER_CHAT_ID`
- Circuit breaker сбрасывается только вручную (Telegram `/resume`)
- Позиции > $500 требуют Telegram-подтверждения (Phase 2)

---

*Проект: Entropy v1.0 | ТЗ: [entropy-tz.md](../Ideas/entropy-tz.md)*
