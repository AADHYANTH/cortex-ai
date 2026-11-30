# Production Readiness — Phase 8

**Verdict: READY WITH DOCUMENTED BLOCKERS — not "FULLY VERIFIED".**

The application, its tests, its deployment path and its backups were verified on
this Linux host. Two criteria cannot be met in this environment (container
startup and macOS), and one dependency advisory has no non-breaking fix. Per the
brief's §17, those are reported as blocked rather than counted as passed.

## Criteria

| Criterion | Status | Basis |
|---|---|---|
| Core workflows implemented and tested | PASS | 149 backend tests; 46/46 end-to-end checks (A–I) |
| Permissions enforced and tested | PASS | Scenario G: cross-workspace 404, out-of-scope token 403, restricted sources filtered in SQL |
| Citations produced and validated | PASS | Scenarios A and C; extractive fallback tested |
| Deletion propagates (chunks, vectors, graph, files) | PASS | Document delete test plus scenario assertions |
| Job recovery after interruption | PASS | Scenario H; worker requeues expired leases |
| No critical or high security issues | PASS | No exploitable finding in code; `npm audit --omit=dev` reports 0 vulnerabilities after the PostCSS override |
| Deployment path works | PARTIAL | `docker compose config` passes, all images build, native startup/readiness/graceful shutdown verified; **container start BLOCKED** by host cgroup mode |
| macOS compatibility | BLOCKED | No Apple hardware |
| Documentation matches the repository | PASS | 11 docs checked against real routes, env vars and scripts |
| Backups restore | PASS | 50 tables, revision `0008_hardening_phase8`, checksum verified |
| Logging and observability | PASS | JSON logs with request ids, `/metrics`, `/readyz`, audit trail |

## Mandatory items not met

1. **Container startup** — blocked by the host, not the code. Docker cannot enter
   its cgroup in threaded mode. Images build; Compose validates.
2. **macOS / Apple silicon verification** — no hardware.

The PostCSS advisory inside Next 15 is closed: `package.json` overrides
`postcss` to `^8.5.33` (resolved 8.5.34) and `npm audit --omit=dev` reports 0
vulnerabilities; `next build` and both browser widths were re-verified after the
change.

## Operational readiness as it stands

- Start: `cp .env.example .env`, set `SECRET_KEY` and `POSTGRES_PASSWORD`,
  `docker compose up -d` (on a suitable host) or run uvicorn + worker natively.
- Health: `/api/v1/healthz` (liveness) and `/api/v1/readyz` (dependencies).
- Backups: nightly `scripts/backup.sh`, restore with `scripts/restore.sh`,
  prove with `scripts/backup_restore_check.py`.
- Degraded mode is explicit: with no LLM endpoint the product answers
  extractively and says so; it never fabricates an answer.

## To move to FULLY VERIFIED

1. Run `docker compose up -d` on a host with the systemd cgroup driver and
   record the result.
2. Repeat the checklist in `audit/MACOS_COMPATIBILITY.md` on an M-series Mac.
3. Migrate to Next.js 16 and re-run `npm audit --omit=dev`, `tsc`, `eslint`,
   the production build and the two browser checks.
4. Run `pip-audit -r backend/requirements.txt`.
5. Let `.github/workflows/ci.yml` run once on GitHub.

None of these require application changes; they are execution gaps in this
environment.
