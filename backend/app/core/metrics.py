"""Minimal in-process Prometheus-style metrics (no extra dependency).

Counters and latency histograms are exposed as text at ``/api/v1/metrics``.
Numbers are per process; scrape every API instance, as with prometheus_client.
"""

import threading
from collections import defaultdict

_lock = threading.Lock()
_http: dict[tuple[str, str, str], int] = defaultdict(int)
_hist: dict[tuple[str, tuple[tuple[str, str], ...]], dict] = {}
_counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _observe(
    name: str, labels: tuple[tuple[str, str], ...], seconds: float, buckets: tuple[float, ...]
) -> None:
    with _lock:
        entry = _hist.get((name, labels))
        if entry is None:
            entry = {
                "buckets": list(buckets),
                "counts": [0] * (len(buckets) + 1),
                "sum": 0.0,
                "count": 0,
            }
            _hist[(name, labels)] = entry
        for index, bound in enumerate(entry["buckets"]):
            if seconds <= bound:
                entry["counts"][index] += 1
        entry["counts"][-1] += 1  # +Inf
        entry["sum"] += seconds
        entry["count"] += 1


def observe_request(method: str, path: str, status: int, seconds: float) -> None:
    with _lock:
        _http[(method, path, str(status))] += 1
    _observe(
        "http_request_duration_seconds",
        (("method", method), ("path", path)),
        seconds,
        DEFAULT_BUCKETS,
    )


def observe_duration(name: str, seconds: float, labels: dict[str, str] | None = None) -> None:
    """Record one observation for a named histogram (retrieval, generation, jobs)."""
    _observe(name, tuple(sorted((labels or {}).items())), seconds, DEFAULT_BUCKETS)


def incr(name: str, **labels: str) -> None:
    key = tuple(sorted((k, str(v)) for k, v in labels.items()))
    with _lock:
        _counters[(name, key)] += 1


def _label_str(labels: tuple[tuple[str, str], ...], extra: str = "") -> str:
    parts = [f'{k}="{_escape(v)}"' for k, v in labels]
    if extra:
        parts.append(extra)
    return "{" + ",".join(parts) + "}" if parts else ""


def render() -> str:
    lines: list[str] = []
    infinite = 'le="+Inf"'
    with _lock:
        lines.append("# TYPE cortex_http_requests_total counter")
        for (method, path, status), count in sorted(_http.items()):
            lines.append(
                f'cortex_http_requests_total{{method="{method}",path="{_escape(path)}",'
                f'status="{status}"}} {count}'
            )
        for (name, labels), entry in sorted(_hist.items()):
            prefix = name if name.startswith("cortex_") else f"cortex_{name}"
            lines.append(f"# TYPE {prefix} histogram")
            for index, bound in enumerate(entry["buckets"]):
                le = f'le="{bound}"'
                lines.append(f"{prefix}_bucket{_label_str(labels, le)} {entry['counts'][index]}")
            lines.append(f"{prefix}_bucket{_label_str(labels, infinite)} {entry['count']}")
            lines.append(f"{prefix}_count{_label_str(labels)} {entry['count']}")
            lines.append(f"{prefix}_sum{_label_str(labels)} {entry['sum']:.6f}")
        for (name, labels), value in sorted(_counters.items()):
            lines.append(f"cortex_{name}{_label_str(labels)} {value:g}")
    lines.append('cortex_build_info{version="8.0"} 1')
    return "\n".join(lines) + "\n"
