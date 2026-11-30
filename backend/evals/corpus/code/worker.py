"""Retry policy for background ingestion workers.

The worker retries transient failures with exponential backoff and gives up
after a fixed number of attempts.
"""

RETRY_LIMIT = 4
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 8.0

TRANSIENT_ERRORS = ("TimeoutError", "ConnectionResetError", "RateLimited")


def backoff_delay(attempt: int) -> float:
    """Delay before retry ``attempt`` (1-based), capped at the maximum."""
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    delay = BACKOFF_BASE_SECONDS * (2 ** (attempt - 1))
    return min(delay, BACKOFF_MAX_SECONDS)


def should_retry(attempt: int, error_name: str) -> bool:
    if attempt >= RETRY_LIMIT:
        return False
    return error_name in TRANSIENT_ERRORS
