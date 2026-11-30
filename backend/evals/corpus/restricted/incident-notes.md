# Incident Registry (restricted source)

Confidential postmortems from the incident registry. Access requires an
explicit source grant.

## INC-2041 — cache stampede after deploy

Severity: Sev-2. Duration: 38 minutes.

Root cause: the deploy removed the **jitter** from cache expiry, so every key
expired at the same second and the database saw a 12x read spike. The fix adds
random jitter of up to 10 percent to every TTL and caps concurrent rebuilds.

## INC-2038 — token refresh loop

Severity: Sev-1. Duration: 11 minutes.

Root cause: a clock skew on one API pod made freshly issued access tokens look
expired. Fix: reject host clocks skewed by more than 5 seconds at startup.

## INC-2033 — duplicate chunks after retry

Severity: Sev-3. Duration: 5 minutes.

Root cause: the worker retried an upload after a timeout without checking the
content hash. Fix: the retry path is idempotent and checks SHA-256 first.
