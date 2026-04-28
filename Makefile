.PHONY: install test lint type fmt docker compose up down e2e bench clean

install:
	pip install -e ".[dev,redis,s3,api,ai,embeddings,github,youtube,ocr]"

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

bench:
	python -m tests.load.bench_pipeline --n 500

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache .vault .bench dist build
	find . -type d -name __pycache__ -exec rm -rf {} +
