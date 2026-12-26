"""Shared semaphore-gated LLM slot acquisition and cancellable thread-pool execution."""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager

from ..errors import OperationCancelled


@contextmanager
def _acquire_llm_slot(
    semaphore: threading.Semaphore | None,
    *,
    cancel_check: Callable[[], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Iterator[None]:
    """Acquire a shared LLM concurrency slot around a leaf completion call."""
    if semaphore is None:
        yield
        return
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("cancelled")
        if cancel_check is not None:
            cancel_check()
        if semaphore.acquire(timeout=0.05):
            break
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("cancelled")
        if cancel_check is not None:
            cancel_check()
        yield
    finally:
        semaphore.release()


def run_cancellable_pool[TKey, TItem, TResult](
    items: Sequence[tuple[TKey, TItem]],
    *,
    max_workers: int,
    worker: Callable[[TKey, TItem], TResult],
    on_complete: Callable[[TKey, Future[TResult]], None],
    check_cancelled: Callable[[], None],
    abort_event: threading.Event,
    first_item_headstart_s: float = 0.0,
    poll_timeout_s: float = 0.1,
) -> None:
    """Run ``worker`` across ``items`` in a bounded pool with cooperative cancellation and abort."""
    if not items:
        return

    pool = ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(items))))
    futures: dict[Future[TResult], TKey] = {}
    aborted = False
    try:
        first_key, first_item = items[0]
        first_future = pool.submit(
            contextvars.copy_context().run, worker, first_key, first_item
        )
        futures[first_future] = first_key
        if len(items) > 1:
            if first_item_headstart_s > 0:
                wait({first_future}, timeout=first_item_headstart_s)
            for key, item in items[1:]:
                futures[
                    pool.submit(contextvars.copy_context().run, worker, key, item)
                ] = key

        pending_set: set[Future[TResult]] = set(futures.keys())
        while pending_set:
            check_cancelled()
            done_set, pending_set = wait(
                pending_set, timeout=poll_timeout_s, return_when=FIRST_COMPLETED
            )
            for future in done_set:
                check_cancelled()
                on_complete(futures[future], future)
    except BaseException:
        aborted = True
        abort_event.set()
        for pending in futures:
            pending.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        if not aborted:
            pool.shutdown(wait=True)
