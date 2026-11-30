# Remaining Issues — Phase 8

Nothing here is reported as passing. Each item states what was verified, what was
not, and what would close it.

## 1. PostCSS advisories through Next.js — RESOLVED

`next@15.5.29` pinned `postcss@8.4.31`, which `npm audit --omit=dev` reported as
vulnerable (GHSA-qx2v-qp2m-jg93 and three others). `package.json` now carries an
`overrides` entry for `postcss@^8.5.33` and the direct devDependency was raised
to match, so the install resolves `postcss@8.5.34` for Next as well. Verified
after the change: `npm audit --omit=dev` reports **0 vulnerabilities**,
`npx next build` exits 0, and the login → dashboard → search/memory flow passes
at 390 px and 1280 px with no layout defects.

The advisory was never reachable at runtime (Cortex does not run PostCSS on
user-supplied CSS), so this is defence in depth, not an incident fix.

## 2. Container startup on this host (environmental, BLOCKED)

Docker cannot create container tasks:

```
cannot enter cgroupv2 "/sys/fs/cgroup/docker" with domain controllers --
it is in threaded mode
```

Images build and Compose validates; runtime behaviour was verified natively.
Not an application defect. **Close it** by running `docker compose up -d` on a
host with the systemd cgroup driver (or Docker Desktop on macOS).

## 3. macOS / Apple silicon (BLOCKED)

No Apple hardware was available. `MACOS_SETUP.md` is a derived recipe, not a
tested procedure; the backup scripts' `shasum` fallback is implemented and was
exercised on Linux by hiding `sha256sum`, but has not run on macOS. **Close it**
with the checklist in `audit/MACOS_COMPATIBILITY.md`.

## 4. Python dependency audit not run

`pip-audit` is not installed in this image and installing new tooling was out of
scope. The CI `security` job runs it with `continue-on-error: true`. **Close it**
with `pip install pip-audit && pip-audit -r backend/requirements.txt`.

## 5. CI workflow not executed on GitHub

`.github/workflows/ci.yml` is written and every command in it passes locally,
but no GitHub Actions run has happened (this workspace has no linked
repository). **Close it** by pushing the repo and letting the workflow run once.

## 6. Cosmetics

- The `/search` page at 1280 px trips one heuristic "overlap" flag in the layout
  checker while rendering correctly (form, filters and mode switch all visible);
  no clipped text, no low contrast. Left as is rather than forcing a layout
  change for a heuristic.
- A dev server that had `.next` replaced underneath it served a stale webpack
  chunk until restarted. The production build — what ships — is unaffected.
