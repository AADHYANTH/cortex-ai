# Ingestion scheduler

The scheduler supports automatic retries for failed ingestion jobs, with three attempts and
exponential backoff between them.

Retries are recorded on the job row so an operator can see the attempt count.
