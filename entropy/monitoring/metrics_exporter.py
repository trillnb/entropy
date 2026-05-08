"""
Prometheus metrics exporter для Grafana dashboard (Phase 2).

Экспортирует метрики на /metrics в формате Prometheus text.
Grafana читает через datasource Prometheus (или напрямую через SimpleJSON).

Метрики:
  entropy_balance_usd           — текущий баланс
  entropy_equity_usd            — total portfolio value
  entropy_open_positions        — количество открытых позиций
  entropy_pnl_usd_total         — суммарный P&L
  entropy_win_rate              — win rate (0..1)
  entropy_sharpe                — Sharpe Ratio
  entropy_max_drawdown          — Max Drawdown (0..1)
  entropy_trading_halted        — 1 если circuit breaker, 0 иначе
  entropy_market_regime         — режим рынка (label)
  entropy_aave_deposited_usd    — сколько в Aave
  entropy_api_latency_seconds   — latency последнего API вызова

Запуск:
  asyncio.create_task(run_exporter())
  → http://0.0.0.0:9090/metrics
"""
import asyncio
import time
from typing import Optional

from loguru import logger

# Состояние метрик (обновляется из main.py)
_state: dict = {}
_started_at: float = time.monotonic()


def update(
    balance: float = 0,
    equity: float = 0,
    open_positions: int = 0,
    pnl_total: float = 0,
    win_rate: float = 0,
    sharpe: float = 0,
    max_drawdown: float = 0,
    trading_halted: bool = False,
    regime: str = "UNKNOWN",
    aave_deposited: float = 0,
    api_latency_sec: Optional[float] = None,
):
    """Вызывать из main.py после каждого цикла."""
    _state.update({
        "balance": balance,
        "equity": equity,
        "open_positions": open_positions,
        "pnl_total": pnl_total,
        "win_rate": win_rate,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "trading_halted": 1 if trading_halted else 0,
        "regime": regime,
        "aave_deposited": aave_deposited,
        "api_latency_sec": api_latency_sec,
        "uptime_sec": time.monotonic() - _started_at,
    })


def _render() -> str:
    """Генерирует текст в формате Prometheus text exposition."""
    s = _state
    regime = s.get("regime", "UNKNOWN")
    lines = [
        "# HELP entropy_balance_usd Current cash balance in USD",
        "# TYPE entropy_balance_usd gauge",
        f'entropy_balance_usd {s.get("balance", 0):.4f}',

        "# HELP entropy_equity_usd Total portfolio value (cash + positions) in USD",
        "# TYPE entropy_equity_usd gauge",
        f'entropy_equity_usd {s.get("equity", 0):.4f}',

        "# HELP entropy_open_positions Number of currently open positions",
        "# TYPE entropy_open_positions gauge",
        f'entropy_open_positions {s.get("open_positions", 0)}',

        "# HELP entropy_pnl_usd_total Cumulative P&L in USD",
        "# TYPE entropy_pnl_usd_total gauge",
        f'entropy_pnl_usd_total {s.get("pnl_total", 0):.4f}',

        "# HELP entropy_win_rate Win rate (0 to 1)",
        "# TYPE entropy_win_rate gauge",
        f'entropy_win_rate {s.get("win_rate", 0):.4f}',

        "# HELP entropy_sharpe Sharpe Ratio",
        "# TYPE entropy_sharpe gauge",
        f'entropy_sharpe {s.get("sharpe", 0):.4f}',

        "# HELP entropy_max_drawdown Maximum drawdown from peak (0 to 1)",
        "# TYPE entropy_max_drawdown gauge",
        f'entropy_max_drawdown {s.get("max_drawdown", 0):.4f}',

        "# HELP entropy_trading_halted 1 if circuit breaker is active",
        "# TYPE entropy_trading_halted gauge",
        f'entropy_trading_halted {s.get("trading_halted", 0)}',

        "# HELP entropy_market_regime Current market regime label",
        "# TYPE entropy_market_regime gauge",
        f'entropy_market_regime{{regime="{regime}"}} 1',

        "# HELP entropy_aave_deposited_usd USDC deposited in Aave V3",
        "# TYPE entropy_aave_deposited_usd gauge",
        f'entropy_aave_deposited_usd {s.get("aave_deposited", 0):.4f}',

        "# HELP entropy_uptime_seconds Seconds since bot started",
        "# TYPE entropy_uptime_seconds counter",
        f'entropy_uptime_seconds {s.get("uptime_sec", 0):.1f}',
    ]
    if s.get("api_latency_sec") is not None:
        lines += [
            "# HELP entropy_api_latency_seconds Latency of last external API call",
            "# TYPE entropy_api_latency_seconds gauge",
            f'entropy_api_latency_seconds {s["api_latency_sec"]:.4f}',
        ]
    return "\n".join(lines) + "\n"


async def _handle(request):
    from aiohttp import web
    return web.Response(text=_render(), content_type="text/plain")


async def run_exporter(port: int = 9090):
    """
    Запускает Prometheus exporter на порту 9090.
    Вызывать: asyncio.create_task(run_exporter())
    """
    from aiohttp import web
    app = web.Application()
    app.router.add_get("/metrics", _handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Prometheus exporter: http://0.0.0.0:{port}/metrics")
    return runner
