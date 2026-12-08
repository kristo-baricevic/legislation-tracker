from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from typing import Any


@dataclass(frozen=True)
class EnhancementPreflight:
    provider: str
    requested_model: str
    reasoning_effort: str
    prompt_version: str
    output_schema_version: str
    source_packet_version: str
    source_fingerprint: str
    request_fingerprint: str
    source_manifest: dict[str, Any]
    source_snapshot: list[dict[str, Any]]
    request_envelope: dict[str, Any]
    request_bytes: bytes
    estimated_input_tokens: int
    truncated: bool
    reader_batches: tuple = ()
    reader_reuse: Any = None
    worker_guard: str | None = None
    prior_reader_items: dict[str, dict[str, Any]] | None = None
    legacy_dependency_request: Callable[[], EnhancementPreflight] | None = None
    historical_page_sources: Callable[[str], Iterable[list[dict[str, Any]]]] | None = (
        None
    )
    # Scheduler-only; never part of the wire request or provider cache identity.
    protected_first_read_calls: int = 0

    @cached_property
    def historical_reader_sources(self):
        from .reader_legacy_context import HistoricalReaderSources

        return HistoricalReaderSources(self)
