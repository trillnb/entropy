import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # режим работы
    MODE = os.getenv("ENTROPY_MODE", "paper")  # "paper" | "live"

    # капитал
    INITIAL_BALANCE_USD     = float(os.getenv("INITIAL_BALANCE_USD", "2000"))
    MAX_POSITION_PCT        = 0.10
    RISK_PER_TRADE_PCT      = 0.02
    KELLY_FRACTION          = 0.25

    # пороги входа
    MIN_EDGE                = 0.08
    MIN_CONFIDENCE          = 0.70
    MIN_KL_DIVERGENCE       = 0.05

    # риск-менеджмент
    MAX_DRAWDOWN_PCT        = 0.15
    STOP_LOSS_DEFAULT_PCT   = 0.05
    TAKE_PROFIT_DEFAULT_PCT = 0.15
    MAX_OPEN_POSITIONS      = 3

    # таймфреймы
    MAIN_TIMEFRAME          = "1h"
    FAST_TIMEFRAME          = "15m"

    # Claude
    CLAUDE_MODEL_ANALYST    = "claude-opus-4-7"
    CLAUDE_MODEL_SCREENER   = "claude-haiku-4-5-20251001"
    CLAUDE_MAX_TOKENS       = 512
    CLAUDE_TIMEOUT_SEC      = 30

    # цикл
    CYCLE_INTERVAL_MINUTES  = 60
    NEWS_FETCH_INTERVAL_MIN = 15

    # DeFi (Phase 3)
    DEFI_ENABLED            = False
    MIN_IDLE_USDC_FOR_DEFI  = 100

    # API keys
    ANTHROPIC_API_KEY       = os.getenv("ANTHROPIC_API_KEY", "")
    TELEGRAM_BOT_TOKEN      = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_OWNER_CHAT_ID  = int(os.getenv("TELEGRAM_OWNER_CHAT_ID", "0"))
    CRYPTOPANIC_API_KEY     = os.getenv("CRYPTOPANIC_API_KEY", "")
    NEWS_API_KEY            = os.getenv("NEWS_API_KEY", "")
    BYBIT_API_KEY           = os.getenv("BYBIT_API_KEY", "")
    BYBIT_API_SECRET        = os.getenv("BYBIT_API_SECRET", "")
    POLYGON_PRIVATE_KEY     = os.getenv("POLYGON_PRIVATE_KEY", "")
    POLYMARKET_API_KEY      = os.getenv("POLYMARKET_API_KEY", "")
    POLYMARKET_API_SECRET   = os.getenv("POLYMARKET_API_SECRET", "")
    POLYMARKET_API_PASSPHRASE = os.getenv("POLYMARKET_API_PASSPHRASE", "")

    # health endpoint
    HEALTH_PORT             = int(os.getenv("HEALTH_PORT", "8080"))

    @classmethod
    def is_paper(cls) -> bool:
        return cls.MODE == "paper"

    @classmethod
    def validate(cls) -> list[str]:
        """Возвращает список отсутствующих обязательных ключей."""
        required = {"ANTHROPIC_API_KEY": cls.ANTHROPIC_API_KEY}
        if not cls.is_paper():
            required["BYBIT_API_KEY"] = cls.BYBIT_API_KEY
        return [k for k, v in required.items() if not v]
