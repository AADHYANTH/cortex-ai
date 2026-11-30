# macOS Compatibility — Phase 8

## Verdict: BLOCKED — not verified

The brief requires testing on macOS, including Apple silicon (M4). This project
was built and verified on **Ubuntu 24.04, x86_64**. No Apple hardware, no macOS,
and no M-series machine were available. Every macOS statement in this repository
(`MACOS_SETUP.md`) is derived from the project's ports and upstream
documentation, **not** from a run on a Mac. It is reported as blocked, not
passed, as required by §17 of the brief.

## What was checked, and how it transfers

| Concern | Linux evidence | macOS exposure |
|---|---|---|
| Container architecture | Images built for amd64; all base images are multi-arch (`pgvector/pgvector:pg16`, `redis:7-alpine`, `python:3.12-slim`, `node:22-alpine`) | arm64 variants should pull without change; **untested** |
| Native dependencies | PyMuPDF, python-docx, tree-sitter install from wheels | arm64 wheels exist upstream; **untested** |
| Shell scripts | `backup.sh`, `restore.sh`, `init_env.sh` use `bash`, POSIX `date -u`, `sha256sum`/`shasum` fallback | `sha256sum` is absent on stock macOS; the scripts use `command -v` checks — **untested on macOS** |
| Case sensitivity | Verified on ext4 (case-sensitive) | macOS default APFS is case-insensitive; import paths here all match exactly, so no known exposure |
| File watching | `next dev` works | macOS `kern.maxfiles` may need raising on large trees |
| Docker Desktop | Verified with Docker 29 on Linux | cgroup failure in this environment is Linux-specific and unrelated to macOS |

## Required follow-up on real hardware

1. `docker compose config -q && docker compose build && docker compose up -d` on
   an M-series Mac with Docker Desktop ≥ 4.30 and 4 GB allocated.
2. `curl -fsS localhost:8000/api/v1/readyz` through the web proxy.
3. `cd backend && python -m pytest tests -q`.
4. `python scripts/backup_restore_check.py --source-url …`.
5. Native (non-container) install path from `MACOS_SETUP.md`.

Record the results here and change this verdict only when they pass.

## Known risk

`sha256sum` does not exist on macOS. This was a real defect: `backup.sh` and
`restore.sh` called it unconditionally. Both now use `sha256sum` when present and
fall back to `shasum -a 256`. The fallback was exercised on Linux by running the
restore with `sha256sum` removed from `PATH` (checksum verified, restore
completed) but has not run on macOS itself.
