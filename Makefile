.PHONY: dev up down test lint format typecheck e2e build migrate backup

dev: ## Start database, cache, migrations, API and web
	./scripts/dev-up.sh

up: ## Build and start the whole stack with docker compose
	docker compose up -d --build

down: ## Stop the compose stack
	docker compose down

test: ## Backend tests with a coverage gate
	cd backend && python3 -m pytest tests -q --cov=app --cov-report=term --cov-fail-under=75

lint: ## Lint and format checks for both apps
	cd backend && python3 -m ruff check app scripts tests sdk && python3 -m ruff format --check app scripts tests sdk
	npx eslint . --max-warnings=0

format: ## Apply formatting
	cd backend && python3 -m ruff format app scripts tests sdk
	npx eslint . --fix

typecheck: ## TypeScript type check
	npx tsc --noEmit

e2e: ## Playwright tests (starts API and web if they are not running)
	npx playwright test

build: ## Production build of the web app
	npm run build

migrate: ## Apply database migrations
	cd backend && python3 -m alembic upgrade head

backup: ## Write a database and storage backup
	./scripts/backup.sh
