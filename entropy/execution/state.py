"""Персистентность состояния между перезапусками."""
import json
import os
from datetime import datetime, timezone
from typing import Any

from loguru import logger

STATE_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "data", "state.json")


def save_state(data: dict):
    data["saved_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)
    logger.debug(f"Состояние сохранено: {STATE_PATH}")


def load_state() -> dict:
    if not os.path.exists(STATE_PATH):
        logger.info("state.json не найден — начинаем с нуля")
        return {}
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        state = json.load(f)
    logger.info(f"Состояние загружено (сохранено {state.get('saved_at', 'unknown')})")
    return state
