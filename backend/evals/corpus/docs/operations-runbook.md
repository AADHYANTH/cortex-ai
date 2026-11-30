# Operations Runbook

## Service level objectives

The search endpoint has a p95 latency objective of **800 milliseconds**. The
chat endpoint has a p95 objective of 6 seconds, because generation is slower
than retrieval. Ingestion jobs must finish within 10 minutes for files below
25 MB.

## Backups

PostgreSQL is backed up with a nightly base backup starting at **02:00 UTC**.
Write-ahead log archiving runs continuously, so point-in-time recovery is
available for the last **30 days**. Backups are verified by restoring into a
staging database every Sunday.

## Failover

The primary has one streaming replica in the same region. Automated failover
promotes the replica and repoints the connection pool; the target recovery time
is **45 seconds**. Applications retry idempotent reads during failover.

## On-call

The on-call rotation is weekly and hands over on Monday at 10:00 UTC. Alerts
page for error-rate above 2 percent for five minutes, p95 latency above the
objective for ten minutes, and replication lag above 30 seconds.

## Incident severity

Sev-1 is total outage or data loss, Sev-2 is degraded retrieval, Sev-3 is a
single non-critical feature. Every Sev-1 requires a written postmortem within
three business days.
