.DEFAULT_GOAL := help
.PHONY: help install browser format check test env up down db migrate demo api monitor contract

-include .env
POSTGRES_PORT ?= 55432
TEST_DATABASE_ADMIN_URL ?= postgresql://postgres:$(POSTGRES_PASSWORD)@127.0.0.1:$(POSTGRES_PORT)/postgres
# The Compose database already has the roles, with the passwords from .env.
TEST_OWNER_PASSWORD ?= $(VETLAB_OWNER_PASSWORD)
TEST_APP_PASSWORD ?= $(VETLAB_APP_PASSWORD)
LOCAL_DATABASE_URL = postgresql+psycopg://vetlab_app:$(VETLAB_APP_PASSWORD)@127.0.0.1:$(POSTGRES_PORT)/vetlab
LOCAL_OWNER_URL = postgresql+psycopg://vetlab_owner:$(VETLAB_OWNER_PASSWORD)@127.0.0.1:$(POSTGRES_PORT)/vetlab
export TEST_DATABASE_ADMIN_URL TEST_OWNER_PASSWORD TEST_APP_PASSWORD
# A global PYTHONPATH, such as the one a sourced ROS 2 setup sets, would put its
# packages and pytest plugins ahead of the virtual environment's.
unexport PYTHONPATH
# Recipes that put a database URL on the command line run silently (@) and say what they
# do instead, so the passwords in the URL do not end up in the terminal or a CI log.

help:
	@echo "install   install dependencies from uv.lock"
	@echo "browser   download the headless Chromium that page captures use"
	@echo "format    format and auto-fix lint findings"
	@echo "check     everything CI runs: format, lint, import rules, types, tests, coverage"
	@echo "test      tests only (integration tests need 'make db')"
	@echo "env       write .env with generated passwords"
	@echo "db        start PostgreSQL from compose.yaml and apply the migrations"
	@echo "demo      import the synthetic world and screen its three candidates; reports and exports in out/"
	@echo "api       serve the API on 127.0.0.1:8000 from the host"
	@echo "monitor   run the due monitoring watches once, from the host"
	@echo "up        build the image and start the stack (database, migrations, API)"
	@echo "down      stop the stack (data volumes are kept)"
	@echo "contract  check the adapters against the real APIs (needs their keys in .env)"

install:
	uv sync --locked

browser:
	uv run playwright install --only-shell chromium

format:
	uv run ruff format .
	uv run ruff check --fix .

check:
	uv run ruff format --check .
	uv run ruff check .
	uv run lint-imports
	uv run mypy
	uv run coverage run -m pytest
	uv run coverage report

test:
	uv run pytest

env:
	@test ! -e .env || { echo ".env exists; move it away to generate a new one"; exit 1; }
	sed -e "s|^POSTGRES_PASSWORD=$$|POSTGRES_PASSWORD=$$(openssl rand -hex 24)|" \
	    -e "s|^VETLAB_OWNER_PASSWORD=$$|VETLAB_OWNER_PASSWORD=$$(openssl rand -hex 24)|" \
	    -e "s|^VETLAB_APP_PASSWORD=$$|VETLAB_APP_PASSWORD=$$(openssl rand -hex 24)|" \
	    -e "s|^VETLAB_CAPTURE_TOKEN=$$|VETLAB_CAPTURE_TOKEN=$$(openssl rand -hex 24)|" \
	    .env.example > .env
	chmod 600 .env
	@echo "Wrote .env with new database passwords and a capture token."

db:
	docker compose up --detach --wait postgres
	@echo "uv run vetlab db upgrade  (as vetlab_owner)"
	@VETLAB_DATABASE_URL=$(LOCAL_OWNER_URL) uv run vetlab db upgrade

demo:
	@echo "uv run vetlab demo --out out  (as vetlab_app)"
	@VETLAB_DATABASE_URL=$(LOCAL_DATABASE_URL) uv run vetlab demo --out out

api:
	@echo "uv run vetlab api  (as vetlab_app)"
	@VETLAB_DATABASE_URL=$(LOCAL_DATABASE_URL) uv run vetlab api

monitor:
	@echo "uv run vetlab monitor run-due  (as vetlab_app)"
	@VETLAB_DATABASE_URL=$(LOCAL_DATABASE_URL) VETLAB_MONITORING_FILE=deploy/monitoring.yaml \
		uv run vetlab monitor run-due

up:
	docker compose build --pull
	docker compose up --detach --wait

down:
	docker compose down

contract:
	CONTRACT=1 uv run pytest -m contract tests/contract
