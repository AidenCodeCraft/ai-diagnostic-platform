"""Request/invocation-scoped memoization for read-only retrieval results."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Dict, Hashable, TypeVar

T = TypeVar("T")


def normalize_search_query(query: str) -> str:
    """Normalize a retrieval query for cache keys only.

    Surrounding whitespace and repeated internal whitespace do not change the
    logical query, so they share one cache entry. The original query is still
    forwarded to the search implementation on a miss.
    """
    return " ".join(str(query or "").split())


class ScopedResultMemo:
    """Memoize successful loader results inside one request or invocation.

    Callers create one instance per request/run; there is deliberately no
    module-level cache, so results cannot leak across requests or instances.
    Results are deep-copied on write and on read to keep downstream merges from
    mutating the cached value. Loader exceptions propagate and are never cached,
    allowing a later call with the same key to retry.
    """

    def __init__(self) -> None:
        self._values: Dict[Hashable, Any] = {}

    def get_or_load(self, key: Hashable, loader: Callable[[], T]) -> T:
        if key in self._values:
            return deepcopy(self._values[key])
        value = loader()
        self._values[key] = deepcopy(value)
        return deepcopy(self._values[key])

    def clear(self) -> None:
        self._values.clear()
