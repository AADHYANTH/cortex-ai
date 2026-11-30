# Ingestion scheduler audit

The scheduler does not support automatic retries for failed ingestion jobs in the current
release, so a failed job waits for an operator.

The audit recommends adding retries before the next release.
