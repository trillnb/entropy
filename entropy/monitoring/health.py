"""
HTTP health endpoint: GET /health → {"status": "ok", "uptime": N}
Используется Docker healthcheck и внешним мониторингом.
"""
import asyncio
from datetime import datetime, timezone
from typing import Optional

from loguru import logger

_started_at: Optional[datetime] = None
_get_state_cb = None  # инжектируется из main.py


def init(get_state_callback=None):
    """Вызвать один раз при старте системы."""
    global _started_at, _get_state_cb
    _started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    _get_state_cb = get_state_callback


def _uptime_sec() -> float:
    if _started_at is None:
        return 0.0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return (now - _started_at).total_seconds()


async def _handle(request):
    """aiohttp handler."""
    import json
    from aiohttp import web

    state = {}
    if _get_state_cb:
        try:
            result = _get_state_cb()
            if asyncio.iscoroutine(result):
                result = await result
            state = result or {}
        except Exception as e:
            logger.warning(f"health state error: {e}")

    body = {
        "status": "ok",
        "uptime": round(_uptime_sec()),
        "mode": state.get("mode", "unknown"),
        "balance": state.get("balance"),
        "open_positions": state.get("open_positions", 0),
        "halted": state.get("halted", False),
        "regime": state.get("regime", "UNKNOWN"),
        "ts": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }
    return web.Response(
        text=json.dumps(body),
        content_type="application/json",
        status=200,
    )


async def run_server(port: int = None):
    """
    Запускает aiohttp-сервер на порту из Config.
    Вызывать через asyncio.create_task(run_server()).
    """
    from aiohttp import web
    from config import Config

    p = port or Config.HEALTH_PORT
    app = web.Application()
    app.router.add_get("/health", _handle)
    app.router.add_get("/", _handle)  # для простоты

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", p)
    await site.start()
    logger.info(f"Health endpoint: http://0.0.0.0:{p}/health")
    return runner
