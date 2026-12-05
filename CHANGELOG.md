# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Per-user AI budgets: chat, research and external API calls are limited per
  minute and per day, returning `429` with `Retry-After` when spent.
- Optional Sentry error tracking (backend) and a browser error reporter that
  forwards uncaught errors to `POST /api/v1/client-errors`.
- Browser security headers: a nonce-based Content-Security-Policy, HSTS in
  production, `X-Frame-Options`, `Referrer-Policy` and `Permissions-Policy`.
- Prometheus scrape configuration and alert rules for API availability, error
  rate and p95 latency (`deploy/`, compose profile `monitoring`).
- Playwright end-to-end tests for sign-up, session, navigation, upload, search
  and chat, run on phone and desktop viewports.
- CI gates for coverage (75%), end-to-end tests, container image scanning with
  Trivy and CycloneDX SBOM output.
- `make dev` / `scripts/dev-up.sh` to start the database, cache, migrations,
  API and web in one command.
- Hashed Python dependency lock (`backend/requirements.lock`) used by the
  Docker image and CI.
- `loadtest/search.js` (k6) for a repeatable search load baseline.

### Changed
- API documentation and the OpenAPI schema are disabled when `APP_ENV` is
  `production`.
- The backend image installs with `--require-hashes` from the lock file.

## [0.1.0] - 2026-11-27

### Added
- Initial release: authentication, spaces, ingestion, hybrid search, grounded
  answers with citations, knowledge graph, research workspace, memory and
  synchronization, GitHub integrations, backups and deployment documentation.
