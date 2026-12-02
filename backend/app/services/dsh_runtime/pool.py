"""Bounded, idle-reaping warm process pool for DeepSeek Harness subprocesses."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from app.services.dsh_runtime.adapter import (
    DshEngineError,
    DshHarnessConfigSpec,
    DshHarnessProtocol,
    build_default_harness,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DshProcessKey:
    """Stable identity for reusing one warm dsh subprocess."""

    tenant_id: str
    agent_id: str
    model_id: str
    cwd: str
    dsh_home: str
    provider: str
    base_url: str


@dataclass(slots=True)
class _PooledEntry:
    key: DshProcessKey
    harness: DshHarnessProtocol
    lock: asyncio.Lock
    last_used_monotonic: float
    in_use: bool = False
    closed: bool = False


class DshProcessPool:
    """Own and bound the lifecycle of warm DeepSeek Harness subprocesses.

    Every acquired harness is serialized per key, bounded by ``max_processes``,
    reaped after ``idle_ttl_seconds``, and explicitly closed on ``close_all()``.
    """

    def __init__(
        self,
        *,
        max_processes: int = 8,
        idle_ttl_seconds: float = 300.0,
        harness_factory: Callable[[DshHarnessConfigSpec], DshHarnessProtocol] = build_default_harness,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_processes <= 0:
            raise ValueError("max_processes must be positive")
        if idle_ttl_seconds <= 0:
            raise ValueError("idle_ttl_seconds must be positive")
        self._max_processes = max_processes
        self._idle_ttl_seconds = idle_ttl_seconds
        self._harness_factory = harness_factory
        self._clock = clock
        self._entries: dict[DshProcessKey, _PooledEntry] = {}
        self._guard = asyncio.Lock()
        self._closed = False

    @property
    def active_count(self) -> int:
        """Number of currently open pooled processes."""
        return len(self._entries)

    @property
    def is_closed(self) -> bool:
        """Whether the pool has been permanently closed."""
        return self._closed

    @staticmethod
    async def _close_entry(entry: _PooledEntry) -> None:
        if entry.closed:
            return
        entry.closed = True
        try:
            await asyncio.to_thread(entry.harness.close)
        except Exception:
            # Close errors during eviction or shutdown are logged so remaining
            # entries still terminate cleanly.
            logger.warning(
                "Failed to close dsh harness for agent=%s",
                entry.key.agent_id,
                exc_info=True,
            )

    async def reap_idle(self) -> int:
        """Evict and close all idle processes past ``idle_ttl_seconds``."""
        now = self._clock()
        to_close: list[_PooledEntry] = []
        async with self._guard:
            expired_keys = [
                key
                for key, entry in self._entries.items()
                if not entry.in_use
                and (now - entry.last_used_monotonic) >= self._idle_ttl_seconds
            ]
            for key in expired_keys:
                to_close.append(self._entries.pop(key))
        for entry in to_close:
            await self._close_entry(entry)
        return len(to_close)

    async def invalidate(self, key: DshProcessKey) -> None:
        """Remove and close a specific pooled harness (e.g. after process failure)."""
        entry: _PooledEntry | None = None
        async with self._guard:
            entry = self._entries.pop(key, None)
        if entry is not None:
            await self._close_entry(entry)

    async def close_all(self) -> None:
        """Close every pooled process and prevent new acquisitions."""
        async with self._guard:
            self._closed = True
            entries = list(self._entries.values())
            self._entries.clear()
        for entry in entries:
            await self._close_entry(entry)

    @asynccontextmanager
    async def acquire(
        self,
        key: DshProcessKey,
        spec: DshHarnessConfigSpec,
    ) -> AsyncIterator[DshHarnessProtocol]:
        """Acquire exclusive use of a warm harness for ``key``."""
        await self.reap_idle()

        evicted: _PooledEntry | None = None
        async with self._guard:
            if self._closed:
                raise DshEngineError(
                    "dsh_pool_closed",
                    "DeepSeek Harness process pool is closed",
                    retryable=True,
                )
            entry = self._entries.get(key)
            if entry is None:
                if len(self._entries) >= self._max_processes:
                    idle_candidates = [
                        candidate
                        for candidate in self._entries.values()
                        if not candidate.in_use
                    ]
                    if not idle_candidates:
                        raise DshEngineError(
                            "dsh_pool_exhausted",
                            "DeepSeek Harness process pool reached maximum capacity",
                            retryable=True,
                        )
                    evicted = min(
                        idle_candidates,
                        key=lambda candidate: candidate.last_used_monotonic,
                    )
                    self._entries.pop(evicted.key, None)
                entry = _PooledEntry(
                    key=key,
                    harness=self._harness_factory(spec),
                    lock=asyncio.Lock(),
                    last_used_monotonic=self._clock(),
                )
                self._entries[key] = entry

        if evicted is not None:
            await self._close_entry(evicted)

        async with entry.lock:
            entry.in_use = True
            entry.last_used_monotonic = self._clock()
            broken = False
            try:
                yield entry.harness
            except DshEngineError as exc:
                if exc.code in {"dsh_protocol_error", "dsh_timeout"}:
                    broken = True
                raise
            finally:
                entry.in_use = False
                entry.last_used_monotonic = self._clock()
                if broken:
                    await self.invalidate(key)
