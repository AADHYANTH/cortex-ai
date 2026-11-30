# Full Test Results

Environment: Ubuntu 24.04, x86_64, 4 vCPU / 8 GB, Python 3.14, Node 24,
PostgreSQL 18 with pgvector, Redis 8. Run 2026-11-27 (UTC).

## Backend suite

| Item | Value |
|---|---|
| Command | `cd backend && python3 -m pytest tests -q -p no:cacheprovider` |
| Database | `cortex_test` (created and owned by `tests/conftest.py`; shell `DATABASE_URL` is overridden) |
| Result | **149 passed in 34.81 s**, exit code 0 |
| Errors | none |
| Evidence | terminal log of this run; `tests/` (14 test modules including `test_hardening_phase8.py`) |

Coverage by area: auth and sessions, spaces and permissions, ingestion for ten
formats, dedup and sensitive rules, keyword/vector/hybrid retrieval, citations,
RAG and chat, research runs, graph extraction and corrections, memory conflicts
and versions, sync full/incremental, GitHub integration and gateway scopes,
external API idempotency, hardening (logout/refresh revocation, lockout,
throttling, readiness, metrics), and security regressions in
`test_security_hardening.py`.

## Static analysis

| Check | Command | Result |
|---|---|---|
| Ruff lint | `cd backend && python3 -m ruff check app scripts tests sdk` | All checks passed |
| Ruff format | `cd backend && python3 -m ruff format --check app scripts tests sdk` | 107 files already formatted |
| TypeScript | `npx tsc --noEmit` | exit 0, no diagnostics |
| ESLint | `npx eslint . --max-warnings=0` | exit 0 |
| Dependency audit | `npm audit --omit=dev` | 0 vulnerabilities (PostCSS override in `package.json`) |
| Next production build | `npx next build` (production server stopped, default `.next`) | exit 0; 12 static pages generated, all routes compiled |

Earlier ESLint runs failed with 942 errors because they linted
`tmp/cortex-deploy-*/web-dist/**`, a generated Next build left behind by an
earlier deployment-script run (now removed). The current config also excludes
`.next-*/**` and `backend/**`, and `tsconfig.json` excludes `backend/` so an
uploaded `.ts` file under `backend/storage/` can no longer break type-checking.

## End-to-end, backup and deployment checks

| Check | Command | Result |
|---|---|---|
| Scenarios A–I | `cd backend && python3 scripts/e2e_phase8.py` | 46/46 checks passed, exit 0 — `audit/END_TO_END_RESULTS.md` |
| Backup/restore | `cd backend && python3 scripts/backup_restore_check.py --source-url postgresql://postgres:postgres@localhost:5432/cortex` | passed: 50 tables, revision `0008_hardening_phase8` |
| Scenario J | `cd backend && python3 scripts/verify_deployment_phase8.py` | 9/9 PASS, exit 0: compose valid, three images built, health/readiness, live heartbeat, graceful SIGTERM, web build — `audit/DEPLOYMENT_VERIFICATION.md` |
| Benchmarks | `cd backend && python3 scripts/benchmark_phase8.py` | completed, exit 0 — `audit/PERFORMANCE_REPORT.md` |
| Browser, production build, 390 px | register → dashboard, `assert_text "Knowledge state"` | pass: interactive, 0 page errors, 0 console errors, 0 failed requests, no overflow, 0 clipped, 0 overlap, 0 low-contrast |
| Browser, production build, 1280 px | login → dashboard → `/search`, `assert_text "Search"` | pass: interactive, 0 page errors, 0 console errors, no overflow, 0 clipped, 0 overlap, 0 low-contrast |

## Not executed

- CI workflow on GitHub (`gh` has no linked repository and no run was requested).
- `pip-audit` — not installed in this image; installing it was out of scope. The
  `security` CI job runs it with `continue-on-error`.
- macOS / Apple silicon — no hardware, see `audit/MACOS_COMPATIBILITY.md`.
