.PHONY: install test lint type fmt check docker up down e2e mcp clean

PYTHON ?= python3.11
VENV := .venv
VENV_PYTHON := $(VENV)/bin/python
VENV_PIP := $(VENV)/bin/pip

install:
	$(PYTHON) -m venv $(VENV)
	$(VENV_PIP) install -e ".[dev,redis,s3]"

test:
	$(VENV_PYTHON) -m pytest -q

lint:
	$(VENV)/bin/ruff check src tests

fmt:
	$(VENV)/bin/ruff format src tests

type:
	$(VENV)/bin/mypy src/socialvault

check: lint type test

docker:
	docker build -t socialvault:dev .

up:
	docker compose up --build -d

down:
	docker compose down

e2e:
	$(VENV)/bin/socialvault ingest --provider demo --user demo

mcp:
	$(VENV)/bin/socialvault-mcp

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache dist build
	find . -type d -name __pycache__ -exec rm -rf {} +
