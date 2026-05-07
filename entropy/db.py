"""SQLite: хранение истории решений, сделок и калибровки."""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from loguru import logger

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "trades.db")


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


@contextmanager
def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS decisions (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp             TEXT NOT NULL,
            platform              TEXT,
            market_question       TEXT,
            symbol                TEXT,
            action                TEXT,
            direction             TEXT,
            our_prob              REAL,
            market_price          REAL,
            edge                  REAL,
            kl_divergence         REAL,
            edge_score            REAL,
            claude_confidence     REAL,
            claude_reasoning      TEXT,
            bayesian_prob         REAL,
            gbm_prob              REAL,
            mc_ci_lower           REAL,
            mc_ci_upper           REAL,
            regime                TEXT,
            bet_amount_usd        REAL,
            kelly_fraction        REAL,
            entry_price           REAL,
            stop_loss_price       REAL,
            take_profit_price     REAL,
            exit_price            REAL,
            exit_timestamp        TEXT,
            final_outcome         REAL,
            pnl_usd               REAL,
            pnl_pct               REAL,
            was_correct           INTEGER,
            close_reason          TEXT
        );

        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp       TEXT NOT NULL,
            total_value     REAL,
            cash_balance    REAL,
            positions_value REAL,
            peak_value      REAL,
            drawdown_pct    REAL,
            regime          TEXT
        );

        CREATE TABLE IF NOT EXISTS calibration_log (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start        TEXT,
            prob_bucket       REAL,
            actual_win_rate   REAL,
            n_trades          INTEGER,
            calibration_error REAL
        );

        CREATE INDEX IF NOT EXISTS idx_decisions_timestamp ON decisions(timestamp);
        CREATE INDEX IF NOT EXISTS idx_decisions_action ON decisions(action);
        """)
    logger.info(f"БД инициализирована: {DB_PATH}")


def save_decision(data: dict) -> int:
    fields = [
        "timestamp", "platform", "market_question", "symbol", "action", "direction",
        "our_prob", "market_price", "edge", "kl_divergence", "edge_score",
        "claude_confidence", "claude_reasoning", "bayesian_prob", "gbm_prob",
        "mc_ci_lower", "mc_ci_upper", "regime", "bet_amount_usd", "kelly_fraction",
        "entry_price", "stop_loss_price", "take_profit_price",
    ]
    row = {f: data.get(f) for f in fields}
    row["timestamp"] = row.get("timestamp") or _utcnow()
    placeholders = ", ".join(f":{f}" for f in fields)
    cols = ", ".join(fields)
    with get_conn() as conn:
        cur = conn.execute(
            f"INSERT INTO decisions ({cols}) VALUES ({placeholders})", row
        )
        return cur.lastrowid


def update_decision_outcome(decision_id: int, trade: dict):
    with get_conn() as conn:
        conn.execute(
            """UPDATE decisions
               SET exit_price=:exit_price, exit_timestamp=:exit_timestamp,
                   pnl_usd=:pnl_usd, pnl_pct=:pnl_pct, was_correct=:was_correct,
                   close_reason=:close_reason
               WHERE id=:id""",
            {
                "exit_price":     trade.get("exit_price"),
                "exit_timestamp": trade.get("closed_at"),
                "pnl_usd":        trade.get("pnl_usd"),
                "pnl_pct":        trade.get("pnl_pct"),
                "was_correct":    1 if trade.get("pnl_usd", 0) > 0 else 0,
                "close_reason":   trade.get("reason"),
                "id":             decision_id,
            }
        )


def save_snapshot(snapshot: dict):
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO portfolio_snapshots
               (timestamp, total_value, cash_balance, positions_value,
                peak_value, drawdown_pct, regime)
               VALUES (:ts, :tv, :cb, :pv, :pk, :dd, :regime)""",
            {
                "ts":     _utcnow(),
                "tv":     snapshot.get("total_value"),
                "cb":     snapshot.get("cash_balance"),
                "pv":     snapshot.get("positions_value"),
                "pk":     snapshot.get("peak_value"),
                "dd":     snapshot.get("drawdown_pct"),
                "regime": snapshot.get("regime"),
            }
        )


def get_recent_decisions(limit: int = 100) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM decisions ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_closed_trades(days: int = 30) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM decisions
               WHERE pnl_usd IS NOT NULL
               AND timestamp >= datetime('now', ?)
               ORDER BY timestamp DESC""",
            (f"-{days} days",)
        ).fetchall()
    return [dict(r) for r in rows]
