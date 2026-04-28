.PHONY: install test lint type fmt docker compose up down e2e mcp clean

install:
	pip install -e ".[dev,redis,s3,github]"

test:
	SOCIALVAULT_OFFLINE=1 pytest -q

lint:
	ruff check src tests

fmt:
	ruff format src tests

type:
	mypy src/socialvault

docker:
	docker build -t socialvault:dev .

up:
	docker compose up --build -d

down:
	docker compose down -v

e2e:
	socialvault ingest --provider demo --user gokul

mcp:
	socialvault-mcp

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache .vault dist build
	find . -type d -name __pycache__ -exec rm -rf {} +
