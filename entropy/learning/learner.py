"""Self-Learning: EntropyLearner — анализ калибровки и улучшение промптов."""
import math
from collections import defaultdict
from datetime import datetime, timezone

from loguru import logger

from entropy import db


class CalibrationAnalyzer:
    """Анализирует, насколько confidence Claude соответствует реальным win rate."""

    BUCKETS = [0.5, 0.6, 0.7, 0.8, 0.9]

    def analyze(self, trades: list[dict]) -> dict[float, dict]:
        """
        Для каждого confidence-bucket считает:
        - количество сделок
        - реальный win rate
        - calibration error (разница)
        """
        buckets: dict[float, list] = defaultdict(list)
        for t in trades:
            conf = t.get("claude_confidence") or 0.0
            outcome = t.get("was_correct")
            if outcome is None:
                continue
            bucket = self._bucket(conf)
            buckets[bucket].append(int(outcome))

        result = {}
        for b in self.BUCKETS:
            outcomes = buckets.get(b, [])
            if len(outcomes) < 5:
                result[b] = {"n": len(outcomes), "win_rate": None, "error": None}
                continue
            wr = sum(outcomes) / len(outcomes)
            error = b - wr  # > 0: Claude самоуверен, < 0: недооценивает
            result[b] = {"n": len(outcomes), "win_rate": wr, "error": error}
            logger.info(
                f"Калибровка confidence={b:.0%}: win_rate={wr:.1%} "
                f"error={error:+.1%} (n={len(outcomes)})"
            )

        return result

    def _bucket(self, conf: float) -> float:
        for b in reversed(self.BUCKETS):
            if conf >= b - 0.05:
                return b
        return self.BUCKETS[0]

    def brier_score(self, trades: list[dict]) -> float:
        """Brier score — мера калибровки (чем меньше, тем лучше)."""
        scores = []
        for t in trades:
            p = t.get("claude_confidence") or 0.5
            o = t.get("was_correct") or 0
            scores.append((p - o) ** 2)
        return sum(scores) / len(scores) if scores else 0.0


class EntropyLearner:
    """
    Раз в неделю:
    1. Загружает историю из SQLite
    2. Анализирует калибровку Claude
    3. Сохраняет отчёт в calibration_log
    4. Формирует топ-10 ошибок для улучшения промпта
       (новый промпт применяется только после ручного review)
    """

    def __init__(self):
        self.calibrator = CalibrationAnalyzer()

    def run_weekly_analysis(self) -> dict:
        trades = db.get_closed_trades(days=30)
        if len(trades) < 10:
            logger.info(f"EntropyLearner: мало данных ({len(trades)} сделок), пропускаем")
            return {"status": "skip", "reason": "not enough data"}

        calibration = self.calibrator.analyze(trades)
        brier = self.calibrator.brier_score(trades)
        top_errors = self._top_errors(trades, n=10)
        prompt_suggestions = self._generate_suggestions(top_errors)

        # Сохраняем в БД
        for bucket, stats in calibration.items():
            if stats["win_rate"] is not None:
                with db.get_conn() as conn:
                    conn.execute(
                        """INSERT INTO calibration_log
                           (week_start, prob_bucket, actual_win_rate, n_trades, calibration_error)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d"),
                            bucket,
                            stats["win_rate"],
                            stats["n"],
                            stats["error"],
                        )
                    )

        report = {
            "status": "ok",
            "total_trades": len(trades),
            "brier_score": round(brier, 4),
            "calibration": calibration,
            "top_errors": top_errors[:3],
            "prompt_suggestions": prompt_suggestions,
        }
        logger.info(f"EntropyLearner: Brier={brier:.4f} trades={len(trades)}")
        return report

    def _top_errors(self, trades: list[dict], n: int = 10) -> list[dict]:
        """Самые убыточные сделки с высоким confidence."""
        errors = [
            t for t in trades
            if t.get("was_correct") == 0 and (t.get("claude_confidence") or 0) >= 0.7
        ]
        errors.sort(key=lambda x: x.get("pnl_usd", 0))
        return errors[:n]

    def _generate_suggestions(self, errors: list[dict]) -> list[str]:
        """Формирует рекомендации для промпта (требует ручного review)."""
        if not errors:
            return ["Нет ошибок с высоким confidence — промпт хорошо откалиброван"]

        suggestions = [
            "⚠️ ТРЕБУЕТ РУЧНОГО REVIEW ПЕРЕД ПРИМЕНЕНИЕМ",
            f"Найдено {len(errors)} ошибок при confidence ≥ 70%",
        ]
        regimes = [e.get("regime", "?") for e in errors]
        if regimes:
            from collections import Counter
            top_regime = Counter(regimes).most_common(1)[0]
            suggestions.append(
                f"Больше всего ошибок в режиме: {top_regime[0]} ({top_regime[1]} раз)"
            )
        return suggestions
