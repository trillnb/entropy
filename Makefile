.PHONY: help test test-fast backtest backtest-real walk-forward run docker-up docker-down docker-logs lint clean

help:
	@echo "Entropy — команды разработки"
	@echo ""
	@echo "  make test            Запустить все тесты (176 тестов)"
	@echo "  make test-fast       Тесты без вывода деталей"
	@echo "  make backtest        Бэктест на mock данных (без ключей)"
	@echo "  make backtest-real   Бэктест на реальных данных Bybit (нужен ключ)"
	@echo "  make walk-forward    Walk-forward validation (5 фолдов)"
	@echo "  make run             Запустить бота локально (paper mode)"
	@echo "  make docker-up       Поднять стек (entropy + prometheus + grafana)"
	@echo "  make docker-down     Остановить стек"
	@echo "  make docker-logs     Логи entropy контейнера"
	@echo "  make lint            Проверка кода (ruff)"
	@echo "  make clean           Удалить кэш и временные файлы"

test:
	python3 -m pytest tests/ -v --tb=short

test-fast:
	python3 -m pytest tests/ -q

backtest:
	python3 backtest/run_backtest.py --strategy trend
	python3 backtest/run_backtest.py --strategy reversion
	python3 backtest/run_backtest.py --strategy drawdown

backtest-real:
	python3 backtest/backtest_real.py --limit 2000

walk-forward:
	python3 backtest/walk_forward.py --strategy trend --folds 5
	python3 backtest/walk_forward.py --strategy reversion --folds 5

run:
	ENTROPY_MODE=paper python3 main.py

docker-up:
	docker-compose up -d --build
	@echo "Entropy:    http://localhost:8080/health"
	@echo "Prometheus: http://localhost:9091"
	@echo "Grafana:    http://localhost:3000  (admin / entropy_admin)"

docker-down:
	docker-compose down

docker-logs:
	docker-compose logs -f entropy

lint:
	@command -v ruff >/dev/null 2>&1 && ruff check entropy/ backtest/ tests/ || echo "ruff не установлен: pip install ruff"

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; true
	find . -name "*.pyc" -delete 2>/dev/null; true
	rm -rf .pytest_cache .mypy_cache
