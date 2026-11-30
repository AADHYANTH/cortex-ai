# Deployment Verification — Phase 8 (Scenario J)

Script: `backend/scripts/verify_deployment_phase8.py`, database `cortex_deploy`,
API on port 8012. Last run: 2026-11-27, **summary PASS (0 failed)**, exit code 0,
135 s (full rerun on the final code, all three container images built with the
updated lockfile).

## Checks and results

| # | Check | Result |
|---|---|---|
| 1 | `docker compose config -q` accepts the manifest | PASS |
| 2 | `.env.example` contains every variable Compose and the app require | PASS |
| 3 | Backend image `cortex-api` builds | PASS |
| 4 | Worker image reuses the API image, worker entrypoint importable | PASS |
| 5 | Web image `cortex-web` builds (multi-stage, standalone output) | PASS |
| 6 | API starts natively against a disposable database and answers `/healthz` | PASS |
| 7 | `/readyz` reports database and vector extension as ok | PASS |
| 8 | Graceful shutdown on SIGTERM within the timeout, no orphan jobs | PASS |
| 9 | Web production build succeeds (`NEXT_DIST_DIR=.next-deploy`, removed afterwards) | PASS |

The script builds images but does not run containers, so it is safe on hosts
whose Docker cannot start containers.

## Blocked: container startup on this host

```
failed to create task for container: ... cannot enter cgroupv2
"/sys/fs/cgroup/docker" with domain controllers -- it is in threaded mode
```

This host runs a threaded cgroup v2 hierarchy; dockerd with the `cgroupfs`
driver cannot create container tasks. Attempts to clear it:

- restarting dockerd with `--exec-opt native.cgroupdriver=cgroupfs` — unchanged;
- `rmdir /sys/fs/cgroup/docker` — `Device or resource busy`.

Images build, `docker compose config` passes, and the exact runtime behaviour
(health, readiness, graceful SIGTERM) was verified natively. **Container
startup is reported BLOCKED, not passed.** On a normal Linux host with the
systemd cgroup driver, `docker compose up -d` is the documented path
(`DEPLOYMENT.md`).

## Runtime notes

- The API process exits with `-15` after SIGTERM. That is uvicorn 0.54
  re-raising the captured signal after a clean shutdown; a minimal app on the
  same version behaves identically, so exit code 143 in `docker ps` is expected
  and not a crash.
- Compose gives the `worker` service the same image and a health check that
  waits for the database; readiness no longer deadlocks on a worker that starts
  before migrations finish.
