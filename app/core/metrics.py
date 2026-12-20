"""In-process metrics in the Prometheus text format, served at ``/metrics``.

Deliberately small (no client library): counters and one latency histogram for
the chat path. Values reset when the process restarts, which is what Prometheus
expects; it computes rates from successive scrapes.
"""

import threading
from collections import defaultdict
from collections.abc import Iterable

Labels = tuple[tuple[str, str], ...]


def _labels(values: dict[str, str]) -> Labels:
    return tuple(sorted(values.items()))


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format(labels: Labels, extra: dict[str, str] | None = None) -> str:
    items = list(labels) + sorted((extra or {}).items())
    if not items:
        return ""
    return "{" + ",".join(f'{key}="{_escape(value)}"' for key, value in items) + "}"


class Counter:
    def __init__(self, name: str, help_text: str) -> None:
        self.name = name
        self.help = help_text
        self._values: dict[Labels, float] = defaultdict(float)
        self._lock = threading.Lock()

    def inc(self, amount: float = 1, **labels: str) -> None:
        with self._lock:
            self._values[_labels(labels)] += amount

    def value(self, **labels: str) -> float:
        return self._values.get(_labels(labels), 0.0)

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} counter"
        for labels, value in sorted(self._values.items()):
            yield f"{self.name}{_format(labels)} {value:g}"


class Histogram:
    def __init__(self, name: str, help_text: str, buckets: tuple[float, ...]) -> None:
        self.name = name
        self.help = help_text
        self.buckets = buckets
        self._counts: dict[Labels, list[int]] = {}
        self._sums: dict[Labels, float] = defaultdict(float)
        self._lock = threading.Lock()

    def observe(self, value: float, **labels: str) -> None:
        key = _labels(labels)
        with self._lock:
            counts = self._counts.setdefault(key, [0] * (len(self.buckets) + 1))
            for index, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[index] += 1
            counts[-1] += 1  # +Inf
            self._sums[key] += value

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} histogram"
        for labels, counts in sorted(self._counts.items()):
            for bound, count in zip(self.buckets, counts, strict=False):
                bucket = _format(labels, {"le": f"{bound:g}"})
                yield f"{self.name}_bucket{bucket} {count}"
            yield f"{self.name}_bucket{_format(labels, {'le': '+Inf'})} {counts[-1]}"
            yield f"{self.name}_sum{_format(labels)} {self._sums[labels]:g}"
            yield f"{self.name}_count{_format(labels)} {counts[-1]}"


CHAT_ANSWERS = Counter(
    "chat_answers_total", "Chat turns by outcome (ok, model_error, error)."
)
CHAT_ANSWER_SECONDS = Histogram(
    "chat_answer_duration_seconds",
    "Time to produce a chat answer, tool calls included.",
    # CPU inference of a small model: most answers take 10-120 s.
    (1, 2.5, 5, 10, 20, 30, 45, 60, 90, 120, 180),
)
CHAT_TOOL_CALLS = Counter(
    "chat_tool_calls_total", "Tool calls requested by the model, by tool and status."
)
CHAT_FEEDBACK = Counter("chat_feedback_total", "Answer ratings given, by rating.")
SIMILAR_FEEDBACK = Counter(
    "similar_incident_feedback_total", "Verdicts on similar-incident suggestions."
)

TICKET_CHANGES = Counter(
    "ticket_changes_total",
    "Ticket change requests by action and outcome (drafted, submitted, applied, "
    "rejected, cancelled, expired, failed).",
)

RERANK_CALLS = Counter("reranker_calls_total", "Reranker outcomes.")
RERANK_SECONDS = Histogram(
    "reranker_duration_seconds", "Reranker request duration.",
    (0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)

RERANK_CANDIDATES = Counter("reranker_candidates_total", "Passages scored.")
RETRIEVAL_CACHE = Counter("retrieval_cache_total", "Retrieval cache outcomes.")

REGISTRY = (
    RERANK_CANDIDATES,
    RETRIEVAL_CACHE,
    RERANK_CALLS,
    RERANK_SECONDS,
    CHAT_ANSWERS,
    CHAT_ANSWER_SECONDS,
    CHAT_TOOL_CALLS,
    CHAT_FEEDBACK,
    SIMILAR_FEEDBACK,
    TICKET_CHANGES,
)


def render() -> str:
    return "\n".join(line for metric in REGISTRY for line in metric.render()) + "\n"
