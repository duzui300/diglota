"""Wave 13B regression tests: parallel chunk-0 dispatch, bounded parallel salvage,
shared per-import semaphore cap, single_slot_local serialization, error thresholds,
and mid-weave / mid-salvage cancellation.
"""

from __future__ import annotations

import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest

from app import ingest
from app.config import Settings
from app.errors import OperationCancelled
from app.ingest import pipeline as pipeline_mod
from app.ingest import weave as weave_mod
from app.ingest.models import ImportError_, WovenChunk, _SilentProgress, _UsageCounter
from app.languages import get_pair
from app.levels import resolve_level, resolve_weave
from app.llm import LLMError, LLMResult


def _es_para(tag: str) -> str:
    """Build a valid bilingual paragraph around ~38% Spanish with an identifying tag."""
    return (
        f"Tag {tag} morning light enters *la ventana abierta* (*the open window*) while "
        "every reader notices *el idioma nuevo* (*the new language*) with calm focus."
    )


class _ConcurrencyTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.total_calls = 0

    def enter(self) -> int:
        with self._lock:
            self.active += 1
            self.total_calls += 1
            if self.active > self.peak:
                self.peak = self.active
            return self.active

    def exit(self) -> None:
        with self._lock:
            self.active -= 1


def test_chunk_zero_does_not_block_remaining_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow or retrying chunk 0 must not block chunks 1..N from running concurrently."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")

    chunk0_started = threading.Event()
    release_chunk0 = threading.Event()
    others_finished = 0
    others_lock = threading.Lock()
    all_others_done = threading.Event()

    def fake_weave_chunk(tutor: Any, *, chunk: str, **kwargs: Any) -> WovenChunk:
        nonlocal others_finished
        if "CHUNK_0" in chunk:
            chunk0_started.set()
            # Wait until chunks 1, 2, 3 have all completed before chunk 0 finishes.
            assert release_chunk0.wait(timeout=3.0), (
                "Deadlock/timeout: chunks 1..3 did not finish while chunk 0 was blocked "
                "(chunk-0 barrier regression)"
            )
            return WovenChunk(paragraphs=[f"WOVEN:{chunk}"], ratio=0.38)

        # Wait briefly for chunk 0 to be running, then complete immediately.
        chunk0_started.wait(timeout=2.0)
        with others_lock:
            others_finished += 1
            if others_finished == 3:
                all_others_done.set()
                release_chunk0.set()
        return WovenChunk(paragraphs=[f"WOVEN:{chunk}"], ratio=0.38)

    monkeypatch.setattr(ingest, "weave_chunk", fake_weave_chunk)

    groups = [[f"CHUNK_{i}"] for i in range(4)]
    tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(model="cloud-model", is_local=False, api_key="sk-test"),
        pair=pair,
    )
    usage = _UsageCounter()
    woven, done_units = pipeline_mod._weave_all_groups(
        tutor,  # type: ignore[arg-type]
        groups=groups,
        focus=[],
        target=0.38,
        requested_level=level,
        grain=grain,
        pair=pair,
        model_name="cloud-model",
        single_slot_local=False,
        mature_words=(),
        review_words=(),
        cache=None,
        usage=usage,
        progress=_SilentProgress(),
        total_units=len(groups) + 3,
    )

    assert all_others_done.is_set()
    assert done_units == 2 + len(groups)
    assert [w.paragraphs[0] for w in woven] == [f"WOVEN:CHUNK_{i}" for i in range(4)]


def test_parallel_salvage_paragraphs_deterministic_order() -> None:
    """Cloud paragraph salvage runs in parallel and preserves exact input order."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")
    tracker = _ConcurrencyTracker()

    pieces = [f"PARA_{i}: The quiet garden wakes at dawn." for i in range(6)]

    def fake_complete(prompt: str, **kwargs: Any) -> LLMResult:
        tracker.enter()
        try:
            idx = next(i for i in range(len(pieces)) if f"PARA_{i}:" in prompt)
            # Invert completion times: earlier pieces sleep longer than later pieces.
            time.sleep(0.015 * (len(pieces) - idx))
            return LLMResult(
                text=_es_para(f"P{idx}"),
                prompt_tokens=10,
                completion_tokens=12,
            )
        finally:
            tracker.exit()

    tutor = types.SimpleNamespace(client=types.SimpleNamespace(complete=fake_complete), pair=pair)
    usage = _UsageCounter()
    result = WovenChunk(paragraphs=[])

    weave_mod._salvage_chunk_pieces(
        tutor,  # type: ignore[arg-type]
        wanted=pieces,
        focus=[],
        target=0.38,
        level=level,
        grain=grain,
        resolved=pair,
        usage=usage,
        progress=_SilentProgress(),
        chunk_label="passage 1 of 1",
        mature_words=(),
        review_words=(),
        cancel_event=None,
        report=lambda _msg: None,
        result=result,
        last_llm_error=None,
        consecutive_llm_errors=0,
        llm_semaphore=threading.BoundedSemaphore(4),
        single_slot_local=False,
    )

    assert tracker.peak > 1, "Expected parallel execution for cloud salvage pieces"
    assert tracker.peak <= 4
    assert tracker.total_calls == len(pieces)
    assert len(result.paragraphs) == len(pieces)
    for i, paragraph in enumerate(result.paragraphs):
        assert f"Tag P{i} " in paragraph
    assert usage.llm_calls == len(pieces)


def test_parallel_salvage_sentences_deterministic_order() -> None:
    """Cloud sentence salvage runs in parallel and rejoins sentences in exact source order."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")
    tracker = _ConcurrencyTracker()

    sentences = [f"SENT{i} opens the door slowly." for i in range(6)]
    single_paragraph = " ".join(sentences)

    def fake_complete(prompt: str, **kwargs: Any) -> LLMResult:
        tracker.enter()
        try:
            idx = next(i for i in range(len(sentences)) if f"SENT{i}" in prompt)
            time.sleep(0.015 * (len(sentences) - idx))
            return LLMResult(text=f"WOVEN_S{idx} abre *la puerta* (*the door*).")
        finally:
            tracker.exit()

    tutor = types.SimpleNamespace(client=types.SimpleNamespace(complete=fake_complete), pair=pair)
    result = WovenChunk(paragraphs=[])

    weave_mod._salvage_chunk_pieces(
        tutor,  # type: ignore[arg-type]
        wanted=[single_paragraph],
        focus=[],
        target=0.38,
        level=level,
        grain=grain,
        resolved=pair,
        usage=None,
        progress=_SilentProgress(),
        chunk_label="passage 1 of 1",
        mature_words=(),
        review_words=(),
        cancel_event=None,
        report=lambda _msg: None,
        result=result,
        last_llm_error=None,
        consecutive_llm_errors=0,
        llm_semaphore=threading.BoundedSemaphore(4),
        single_slot_local=False,
    )

    assert tracker.peak > 1
    assert tracker.peak <= 4
    assert len(result.paragraphs) == 1
    joined = result.paragraphs[0]
    positions = [joined.index(f"WOVEN_S{i}") for i in range(len(sentences))]
    assert positions == sorted(positions)


def test_shared_semaphore_caps_concurrent_salvage_without_deadlock() -> None:
    """When all active chunks enter salvage simultaneously, peak in-flight stays <= cap with no deadlock."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")
    tracker = _ConcurrencyTracker()

    # 4 chunks x 4 paragraphs each = 16 salvage pieces after whole-chunk attempts return empty.
    groups = [
        [f"C{c}_P{p}: Quiet morning air drifts over the hillside." for p in range(4)]
        for c in range(4)
    ]

    def fake_complete(prompt: str, **kwargs: Any) -> LLMResult:
        tracker.enter()
        try:
            time.sleep(0.025)
            # Whole-chunk prompts contain multiple paragraph markers/lines (e.g., C{c}_P0 and C{c}_P1).
            matched = [
                f"C{c}_P{p}"
                for c in range(4)
                for p in range(4)
                if f"C{c}_P{p}:" in prompt
            ]
            if len(matched) > 1:
                # Force empty output on whole-chunk attempts so all 4 chunks enter salvage concurrently.
                return LLMResult(text="", prompt_tokens=5, completion_tokens=0)
            assert len(matched) == 1
            return LLMResult(
                text=_es_para(matched[0]),
                prompt_tokens=10,
                completion_tokens=15,
            )
        finally:
            tracker.exit()

    tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(
            model="cloud-model", is_local=False, api_key="sk-test", complete=fake_complete
        ),
        pair=pair,
    )
    usage = _UsageCounter()
    woven, done_units = pipeline_mod._weave_all_groups(
        tutor,  # type: ignore[arg-type]
        groups=groups,
        focus=[],
        target=0.38,
        requested_level=level,
        grain=grain,
        pair=pair,
        model_name="cloud-model",
        single_slot_local=False,
        mature_words=(),
        review_words=(),
        cache=None,
        usage=usage,
        progress=_SilentProgress(),
        total_units=len(groups) + 3,
    )

    cap = pipeline_mod._CLOUD_WEAVE_CONCURRENCY
    assert tracker.peak > 1, "Expected concurrent LLM calls on cloud model"
    assert tracker.peak <= cap, f"Peak in-flight {tracker.peak} exceeded shared cap {cap}"
    assert done_units == 2 + len(groups)
    # 4 chunks * (3 whole-chunk attempts + 4 salvage pieces) = 28 calls
    assert usage.llm_calls == 28
    for c in range(4):
        assert len(woven[c].paragraphs) == 4
        for p in range(4):
            assert f"Tag C{c}_P{p} " in woven[c].paragraphs[p]


def test_single_slot_local_serializes_chunks_and_salvage() -> None:
    """When single_slot_local=True, both chunk weaving and salvage stay strictly serial (peak == 1)."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")
    tracker = _ConcurrencyTracker()

    groups = [
        [f"LOC{c}_P{p}: Simple local sentence in English." for p in range(3)]
        for c in range(3)
    ]

    def fake_complete(prompt: str, **kwargs: Any) -> LLMResult:
        active = tracker.enter()
        try:
            assert active == 1, f"Expected strict serialization, saw {active} concurrent calls"
            time.sleep(0.01)
            matched = [
                f"LOC{c}_P{p}"
                for c in range(3)
                for p in range(3)
                if f"LOC{c}_P{p}:" in prompt
            ]
            if len(matched) > 1:
                return LLMResult(text="")
            return LLMResult(text=_es_para(matched[0]))
        finally:
            tracker.exit()

    tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(
            model="local-llama", is_local=True, api_key="", complete=fake_complete
        ),
        pair=pair,
    )
    usage = _UsageCounter()
    woven, _ = pipeline_mod._weave_all_groups(
        tutor,  # type: ignore[arg-type]
        groups=groups,
        focus=[],
        target=0.38,
        requested_level=level,
        grain=grain,
        pair=pair,
        model_name="local-llama",
        single_slot_local=True,
        mature_words=(),
        review_words=(),
        cache=None,
        usage=usage,
        progress=_SilentProgress(),
        total_units=len(groups) + 3,
    )

    assert tracker.peak == 1
    assert tracker.total_calls == 3 * (3 + 3)
    for c in range(3):
        assert len(woven[c].paragraphs) == 3
        for p in range(3):
            assert f"Tag LOC{c}_P{p} " in woven[c].paragraphs[p]


def test_salvage_fatal_error_and_two_piece_error_abort_and_single_error_fallback() -> None:
    """Verify fatal LLMError abort, 2-piece-error abort, and 1-piece-error fallback with ordered notes."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")
    pieces = [f"ERR_P{i}: A short paragraph about walking." for i in range(5)]

    # 1. Fatal LLMError aborts immediately with retryable=False and status_code preserved.
    def fatal_complete(prompt: str, **kwargs: Any) -> LLMResult:
        if "ERR_P0:" in prompt:
            raise LLMError("invalid key", status_code=401, fatal=True)
        time.sleep(0.05)
        return LLMResult(text=_es_para("OK"))

    tutor_fatal = types.SimpleNamespace(client=types.SimpleNamespace(complete=fatal_complete), pair=pair)
    with pytest.raises(ImportError_) as exc_fatal:
        weave_mod._salvage_chunk_pieces(
            tutor_fatal,  # type: ignore[arg-type]
            wanted=pieces,
            focus=[],
            target=0.38,
            level=level,
            grain=grain,
            resolved=pair,
            usage=None,
            progress=_SilentProgress(),
            chunk_label="chunk 1",
            mature_words=(),
            review_words=(),
            cancel_event=None,
            report=lambda _msg: None,
            result=WovenChunk(paragraphs=[]),
            last_llm_error=None,
            consecutive_llm_errors=0,
            llm_semaphore=threading.BoundedSemaphore(4),
            single_slot_local=False,
        )
    assert exc_fatal.value.retryable is False
    assert exc_fatal.value.status_code == 401

    # 2. Two transient LLMError failures abort with retryable=True.
    def two_errors_complete(prompt: str, **kwargs: Any) -> LLMResult:
        if "ERR_P0:" in prompt or "ERR_P2:" in prompt:
            raise LLMError("upstream timeout", status_code=503, fatal=False)
        time.sleep(0.04)
        return LLMResult(text=_es_para("OK"))

    tutor_two = types.SimpleNamespace(client=types.SimpleNamespace(complete=two_errors_complete), pair=pair)
    with pytest.raises(ImportError_) as exc_two:
        weave_mod._salvage_chunk_pieces(
            tutor_two,  # type: ignore[arg-type]
            wanted=pieces,
            focus=[],
            target=0.38,
            level=level,
            grain=grain,
            resolved=pair,
            usage=None,
            progress=_SilentProgress(),
            chunk_label="chunk 1",
            mature_words=(),
            review_words=(),
            cancel_event=None,
            report=lambda _msg: None,
            result=WovenChunk(paragraphs=[]),
            last_llm_error=None,
            consecutive_llm_errors=0,
            llm_semaphore=threading.BoundedSemaphore(4),
            single_slot_local=False,
        )
    assert exc_two.value.retryable is True
    assert exc_two.value.status_code == 503

    # 3. Single transient piece error falls back to source piece and records note deterministically.
    def one_error_complete(prompt: str, **kwargs: Any) -> LLMResult:
        idx = next(i for i in range(len(pieces)) if f"ERR_P{i}:" in prompt)
        time.sleep(0.01 * (len(pieces) - idx))
        if idx == 1:
            raise LLMError("temporary glitch", status_code=502, fatal=False)
        return LLMResult(text=_es_para(f"OK{idx}"))

    tutor_one = types.SimpleNamespace(client=types.SimpleNamespace(complete=one_error_complete), pair=pair)
    res_one = WovenChunk(paragraphs=[])
    weave_mod._salvage_chunk_pieces(
        tutor_one,  # type: ignore[arg-type]
        wanted=pieces,
        focus=[],
        target=0.38,
        level=level,
        grain=grain,
        resolved=pair,
        usage=None,
        progress=_SilentProgress(),
        chunk_label="chunk 1",
        mature_words=(),
        review_words=(),
        cancel_event=None,
        report=lambda _msg: None,
        result=res_one,
        last_llm_error=None,
        consecutive_llm_errors=0,
        llm_semaphore=threading.BoundedSemaphore(4),
        single_slot_local=False,
    )
    assert len(res_one.paragraphs) == len(pieces)
    assert res_one.paragraphs[1] == pieces[1]
    assert "Tag OK0 " in res_one.paragraphs[0]
    assert "Tag OK2 " in res_one.paragraphs[2]
    assert any("piece 2 failed: temporary glitch" in note for note in res_one.notes)


def test_cancel_mid_weave_and_mid_salvage() -> None:
    """Cancelling mid-weave or mid-salvage raises OperationCancelled promptly without hanging."""
    pair = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("phrases")

    # Subcase A: cancel mid-salvage
    cancel_flag = threading.Event()
    worker_started = threading.Event()
    worker_unblocked = threading.Event()

    class _CancelProgress:
        def step(self, name: str, **kwargs: Any) -> None:
            pass

        def check(self) -> None:
            if cancel_flag.is_set():
                raise OperationCancelled("cancelled during salvage")

    def blocking_complete(
        prompt: str,
        *,
        cancel_event: threading.Event | None = None,
        cancel_check: Any = None,
        **kwargs: Any,
    ) -> LLMResult:
        worker_started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                worker_unblocked.set()
                raise OperationCancelled("cancelled via event")
            if cancel_check is not None:
                cancel_check()
            time.sleep(0.01)
        return LLMResult(text=_es_para("LATE"))

    tutor = types.SimpleNamespace(client=types.SimpleNamespace(complete=blocking_complete), pair=pair)
    pieces = [f"CAN_P{i}: Wait for cancellation." for i in range(6)]

    def trigger_cancel() -> None:
        worker_started.wait(timeout=2.0)
        cancel_flag.set()

    threading.Thread(target=trigger_cancel, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(OperationCancelled):
        weave_mod._salvage_chunk_pieces(
            tutor,  # type: ignore[arg-type]
            wanted=pieces,
            focus=[],
            target=0.38,
            level=level,
            grain=grain,
            resolved=pair,
            usage=None,
            progress=_CancelProgress(),
            chunk_label="passage 1 of 2",
            mature_words=(),
            review_words=(),
            cancel_event=None,
            report=lambda _msg: None,
            result=WovenChunk(paragraphs=[]),
            last_llm_error=None,
            consecutive_llm_errors=0,
            llm_semaphore=threading.BoundedSemaphore(4),
            single_slot_local=False,
        )
    elapsed = time.monotonic() - started
    assert elapsed < 1.5, f"Mid-salvage cancellation took too long ({elapsed:.2f}s)"
    assert worker_unblocked.wait(timeout=1.0), "Salvage worker did not observe abort event"

    # Subcase B: cancel mid-weave across parallel chunk workers
    weave_cancel_flag = threading.Event()
    weave_started = threading.Event()
    weave_unblocked = threading.Event()

    class _WeaveCancelProgress:
        def step(self, name: str, **kwargs: Any) -> None:
            pass

        def check(self) -> None:
            if weave_cancel_flag.is_set():
                raise OperationCancelled("cancelled during weave")

    def blocking_weave_complete(
        prompt: str,
        *,
        cancel_event: threading.Event | None = None,
        cancel_check: Any = None,
        **kwargs: Any,
    ) -> LLMResult:
        weave_started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                weave_unblocked.set()
                raise OperationCancelled("cancelled via abort_event")
            if cancel_check is not None:
                cancel_check()
            time.sleep(0.01)
        return LLMResult(text=_es_para("LATE"))

    weave_tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(
            model="cloud-model", is_local=False, api_key="sk-test", complete=blocking_weave_complete
        ),
        pair=pair,
    )
    groups = [[f"WEAVE_C{i}: Wait for cancellation."] for i in range(4)]

    def trigger_weave_cancel() -> None:
        weave_started.wait(timeout=2.0)
        weave_cancel_flag.set()

    threading.Thread(target=trigger_weave_cancel, daemon=True).start()
    weave_start = time.monotonic()
    with pytest.raises(OperationCancelled):
        pipeline_mod._weave_all_groups(
            weave_tutor,  # type: ignore[arg-type]
            groups=groups,
            focus=[],
            target=0.38,
            requested_level=level,
            grain=grain,
            pair=pair,
            model_name="cloud-model",
            single_slot_local=False,
            mature_words=(),
            review_words=(),
            cache=None,
            usage=_UsageCounter(),
            progress=_WeaveCancelProgress(),
            total_units=len(groups) + 3,
        )
    weave_elapsed = time.monotonic() - weave_start
    assert weave_elapsed < 1.5, f"Mid-weave cancellation took too long ({weave_elapsed:.2f}s)"
    assert weave_unblocked.wait(timeout=1.0), "Weave worker did not observe abort_event"

    # Subcase C: cancel while blocked waiting for a semaphore slot
    held_sem = threading.BoundedSemaphore(1)
    held_sem.acquire()
    slot_cancel = threading.Event()
    threading.Timer(0.05, slot_cancel.set).start()
    slot_start = time.monotonic()
    try:
        with pytest.raises(OperationCancelled):
            with weave_mod._acquire_llm_slot(held_sem, cancel_event=slot_cancel):
                pass  # pragma: no cover
        assert time.monotonic() - slot_start < 1.0
    finally:
        held_sem.release()


def test_backwards_compat_minimal_weave_chunk_monkeypatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Monkeypatched weave_chunk without llm_semaphore / single_slot_local still works via call_compat."""
    def legacy_weave_chunk(tutor: Any, *, chunk: str, focus: Any, target: float, level: Any, weave: Any) -> WovenChunk:
        paras = [p for p in chunk.split("\n") if p.strip()]
        return WovenChunk(paragraphs=[_es_para(f"L{i}") for i in range(len(paras))], ratio=0.38)

    monkeypatch.setattr(ingest, "weave_chunk", legacy_weave_chunk)
    monkeypatch.setattr(
        ingest,
        "choose_focus_vocabulary",
        lambda *a, **kw: [{"target": "la ventana", "gloss": "the window"}],
    )
    monkeypatch.setattr(ingest, "build_anchors", lambda *a, **kw: ([], []))

    tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(model="cloud-model", is_local=False, api_key="sk-test"),
        pair=None,
    )
    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    body = "\n\n".join(
        "Morning light drifts across the quiet valley while readers practice natural phrases every day. " * 12
        for _ in range(4)
    )
    report = ingest.import_article(
        text=f"Parallel Compat Test\n\n{body}",
        settings=settings,
        tutor=tutor,  # type: ignore[arg-type]
        level_code="B1",
        ratio=0.38,
    )
    assert report["paragraphs"] == 4
    assert report["target_ratio"] > 0.0
