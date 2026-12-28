"""In-process pub/sub event broker for background job updates."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from collections.abc import Callable

log = logging.getLogger("diglot.jobs")

# Minimum seconds between queue-overflow warnings per subscriber.
_DROP_WARN_INTERVAL_S = 30.0


class JobEventBroker:
    """Thread-safe fan-out broker for sync and asyncio job update subscribers."""

    def __init__(
        self,
        *,
        drop_warn_interval_s: float = _DROP_WARN_INTERVAL_S,
        max_queue_size: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._subscribers: set[queue.Queue[str | None]] = set()
        self._async_subscribers: set[
            tuple[asyncio.AbstractEventLoop, asyncio.Queue[str | None]]
        ] = set()
        self._dropped_events = 0
        self._drop_warn_interval_s = drop_warn_interval_s
        self._drop_state: dict[object, tuple[int, float]] = {}
        self._max_queue_size = max_queue_size
        self._clock = clock

    @property
    def dropped_events(self) -> int:
        """Total number of job update events dropped due to full subscriber queues."""
        with self._lock:
            return self._dropped_events

    def subscribe(self) -> queue.Queue[str | None]:
        channel: queue.Queue[str | None] = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subscribers.add(channel)
        return channel

    def unsubscribe(self, channel: queue.Queue[str | None]) -> None:
        with self._lock:
            self._subscribers.discard(channel)
            self._drop_state.pop(channel, None)

    def subscribe_async(
        self, loop: asyncio.AbstractEventLoop
    ) -> asyncio.Queue[str | None]:
        channel: asyncio.Queue[str | None] = asyncio.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._async_subscribers.add((loop, channel))
        return channel

    def unsubscribe_async(
        self,
        loop: asyncio.AbstractEventLoop,
        channel: asyncio.Queue[str | None],
    ) -> None:
        with self._lock:
            self._async_subscribers.discard((loop, channel))
            self._drop_state.pop(channel, None)

    def _record_dropped_event(
        self,
        channel: object,
        *,
        job_id: str = "",
        kind: str = "sync",
    ) -> None:
        should_warn = False
        with self._lock:
            self._dropped_events += 1
            total_dropped = self._dropped_events
            prev_drops, last_warned = self._drop_state.get(channel, (0, 0.0))
            channel_drops = prev_drops + 1
            now = self._clock()
            if last_warned == 0.0 or (now - last_warned) >= self._drop_warn_interval_s:
                should_warn = True
                last_warned = now
            self._drop_state[channel] = (channel_drops, last_warned)
            active_subscribers = len(self._subscribers) + len(self._async_subscribers)
        if should_warn:
            log.warning(
                "JobManager dropped %d event(s) for slow %s subscriber "
                "(total_dropped=%d, active_subscribers=%d, job_id=%s)",
                channel_drops,
                kind,
                total_dropped,
                active_subscribers,
                job_id or "-",
            )

    def publish(self, payload: str, *, job_id: str = "") -> None:
        """Broadcast a serialized job update to all subscribers without blocking."""
        with self._lock:
            channels = list(self._subscribers)
            async_channels = list(self._async_subscribers)
        for channel in channels:
            try:
                channel.put_nowait(payload)
            except queue.Full:
                self._record_dropped_event(channel, job_id=job_id, kind="sync")
        for loop, async_channel in async_channels:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(
                        _async_put,
                        async_channel,
                        payload,
                        lambda ch=async_channel, jid=job_id: self._record_dropped_event(
                            ch, job_id=jid, kind="async"
                        ),
                    )
                except RuntimeError:
                    pass

    def close(self) -> None:
        """Wake all active subscribers with a sentinel ``None`` event."""
        with self._lock:
            channels = list(self._subscribers)
            async_channels = list(self._async_subscribers)
        for channel in channels:
            try:
                channel.put_nowait(None)
            except queue.Full:
                pass
        for loop, async_channel in async_channels:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(_async_put, async_channel, None)
                except RuntimeError:
                    pass


def _async_put(
    channel: asyncio.Queue[str | None],
    item: str | None,
    on_full: Callable[[], None] | None = None,
) -> None:
    try:
        channel.put_nowait(item)
    except asyncio.QueueFull:
        if on_full is not None:
            on_full()
        else:
            log.warning("JobManager dropped event for slow async subscriber")
