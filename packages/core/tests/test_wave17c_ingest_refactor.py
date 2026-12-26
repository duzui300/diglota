"""Wave 17C unit tests: cache_keys, scoring, chunking, concurrency, WeaveContext, and AST invariants."""

from __future__ import annotations

import ast
import hashlib
import threading
import time
import types
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest

from app import cache_keys, ingest, tutor
from app.config import Settings
from app.errors import OperationCancelled
from app.ingest import chunking, concurrency, models, scoring
from app.ingest.cache import anchors_cache_key, focus_cache_key, weave_cache_key
from app.ingest.models import WeaveClientContext, WeaveContext, resolve_weave_context
from app.ingest.prompts import build_anchors, choose_focus_vocabulary
from app.ingest.weave import weave_chunk
from app.languages import DEFAULT_PAIR_ID, get_pair
from app.levels import resolve_level, resolve_weave
from app.llm import LLMResult


def _es_para(tag: str = "A") -> str:
    return (
        f"Section {tag} morning light enters *la ventana abierta* (*the open window*) while "
        "every reader notices *el idioma nuevo* (*the new language*) with calm focus."
    )


# ---------------------------------------------------------------------------
# cache_keys.py & backwards-compatible tutor.py re-exports
# ---------------------------------------------------------------------------


def test_cache_keys_module_and_tutor_reexports() -> None:
    assert tutor.PROMPT_VERSION is cache_keys.PROMPT_VERSION
    assert tutor.cache_key is cache_keys.cache_key

    en_es = get_pair("en-es")
    en_fr = get_pair("en-fr")
    assert cache_keys.cache_key("weave", "abc") == f"weave:v{cache_keys.PROMPT_VERSION['weave']}:abc"
    assert cache_keys.cache_key("weave", "abc", pair=DEFAULT_PAIR_ID) == cache_keys.cache_key("weave", "abc")
    assert cache_keys.cache_key("weave", "abc", pair=en_es) == cache_keys.cache_key("weave", "abc")
    assert (
        cache_keys.cache_key("weave", "abc", pair=en_fr)
        == f"weave:v{cache_keys.PROMPT_VERSION['weave']}:en-fr:abc"
    )
    assert cache_keys.cache_key("weave", "abc", pair="en-fr") == cache_keys.cache_key("weave", "abc", pair=en_fr)


def test_ingest_cache_keys_preserve_exact_format_for_default_and_non_default_pairs() -> None:
    level = resolve_level("B1")
    en_es = get_pair("en-es")
    en_fr = get_pair("en-fr")
    focus = [{"target": "la ventana", "gloss": "the window"}]

    # focus_cache_key
    expected_focus_digest = hashlib.sha256(f"hello world|{level.code}|gpt-4o".encode()).hexdigest()[:24]
    assert (
        focus_cache_key("hello world", level, model="gpt-4o", pair=en_es)
        == f"focus:v{cache_keys.PROMPT_VERSION['focus']}:{expected_focus_digest}"
    )
    assert (
        focus_cache_key("hello world", level, model="gpt-4o", pair=en_fr)
        == f"focus:v{cache_keys.PROMPT_VERSION['focus']}:en-fr:{expected_focus_digest}"
    )

    # weave_cache_key
    w_es = weave_cache_key("chunk text", focus, 0.38, level, "chunk", model="gpt-4o", pair=en_es)
    w_fr = weave_cache_key("chunk text", focus, 0.38, level, "chunk", model="gpt-4o", pair=en_fr)
    assert w_es.startswith(f"weave:v{cache_keys.PROMPT_VERSION['weave']}:")
    assert ":en-es:" not in w_es
    assert w_fr.startswith(f"weave:v{cache_keys.PROMPT_VERSION['weave']}:en-fr:")

    # anchors_cache_key
    a_es = anchors_cache_key("woven body", focus, model="gpt-4o", pair=en_es)
    a_fr = anchors_cache_key("woven body", focus, model="gpt-4o", pair=en_fr)
    assert a_es.startswith(f"anchors:v{cache_keys.PROMPT_VERSION['anchors']}:")
    assert a_fr.startswith(f"anchors:v{cache_keys.PROMPT_VERSION['anchors']}:en-fr:")


# ---------------------------------------------------------------------------
# scoring.py
# ---------------------------------------------------------------------------


def test_scoring_measurement_helpers() -> None:
    en_es = get_pair("en-es")
    assert scoring._ratio_of("", pair=en_es) == 0.0
    assert scoring._measure(_es_para(), pair=en_es) == scoring._ratio_of(_es_para(), pair=en_es)
    assert scoring._prose_word_count("hello (*gloss*) world", pair=en_es) == 2
    assert scoring._sentence_count("First sentence. Second sentence!", pair=en_es) == 2
    assert scoring._is_quote_heavy('He said "a very long quoted sentence here in full" softly.') is True
    assert scoring._is_quote_heavy("Plain prose without any quotations.") is False

    # Spread is 0 when fewer than 2 paragraphs meet the word floor.
    assert scoring._spread(["short para", "another short"], pair=en_es) == 0.0


def test_evaluate_weave_attempt_accepts_rejects_and_redistributes() -> None:
    en_es = get_pair("en-es")
    grain = resolve_weave("chunk")

    # Empty output returns None.
    assert (
        scoring._evaluate_weave_attempt(
            "   ",
            attempt=1,
            wanted=["One sentence."],
            source_words=2,
            target=0.38,
            ask=0.38,
            tolerance=0.18,
            spread_limit=0.62,
            grain=grain,
            resolved=en_es,
        )
        is None
    )

    # Truncated output is rejected with score[0] == 0 and retry feedback.
    trunc = scoring._evaluate_weave_attempt(
        "Short *ventana*.",
        attempt=1,
        wanted=["A much longer source paragraph with many English words to preserve completely."],
        source_words=30,
        target=0.38,
        ask=0.38,
        tolerance=0.25,
        spread_limit=0.62,
        grain=grain,
        resolved=en_es,
    )
    assert trunc is not None
    assert trunc.accepted is False
    assert trunc.score[0] == 0
    assert trunc.feedback is not None and "Every sentence must be present" in trunc.feedback

    # Amount off adjusts next_ask and includes direction feedback.
    too_english = scoring._evaluate_weave_attempt(
        "Morning light enters the open window while every reader notices the new language with calm focus.",
        attempt=1,
        wanted=["Morning light enters the open window while every reader notices the new language with calm focus."],
        source_words=16,
        target=0.50,
        ask=0.50,
        tolerance=0.10,
        spread_limit=0.62,
        grain=grain,
        resolved=en_es,
    )
    assert too_english is not None
    assert too_english.accepted is False
    assert too_english.next_ask > 0.50
    assert too_english.feedback is not None and "more Spanish" in too_english.feedback

    # Merged single paragraph is redistributed back to 2 wanted paragraphs.
    merged = f"{_es_para('1')} {_es_para('2')}"
    ev = scoring._evaluate_weave_attempt(
        merged,
        attempt=1,
        wanted=["First wanted paragraph.", "Second wanted paragraph."],
        source_words=20,
        target=scoring._measure(merged, pair=en_es),
        ask=scoring._measure(merged, pair=en_es),
        tolerance=0.20,
        spread_limit=0.90,
        grain=grain,
        resolved=en_es,
    )
    assert ev is not None
    assert len(ev.paragraphs) == 2
    assert ev.accepted is True
    assert any("redistributed to 2" in note for note in ev.notes)


# ---------------------------------------------------------------------------
# chunking.py
# ---------------------------------------------------------------------------


def test_chunking_split_redistribute_and_chunk_pieces() -> None:
    # JSON format
    assert chunking._split_paragraphs('{"paragraphs": ["Para one.", "Para  two."]}') == [
        "Para one.",
        "Para two.",
    ]
    # PARAGRAPH_MARK format with code fence
    assert chunking._split_paragraphs("```\nFirst para\n@@@\nSecond para\n```") == [
        "First para",
        "Second para",
    ]
    # Blank line format
    assert chunking._split_paragraphs("Alpha\n\nBeta\n\n") == ["Alpha", "Beta"]

    # Redistribute
    en_es = get_pair("en-es")
    redist = chunking._redistribute(
        ["One sentence here. Two sentence here. Three sentence here."],
        ["short", "longer paragraph with more words"],
        pair=en_es,
    )
    assert len(redist) == 2

    # Chunk paragraphs
    chunks = chunking._chunk_paragraphs(["one two three", "four five six", "seven eight"], max_words=4, pair=en_es)
    assert chunks == [["one two three"], ["four five six"], ["seven eight"]]

    # Chunk pieces with headings
    pieces = [("h", "Intro"), ("p", "one two"), ("p", "three four"), ("h", "Next"), ("p", "five six")]
    groups, layout = chunking._chunk_pieces(pieces, max_words=3, pair=en_es)
    assert groups == [["one two"], ["three four"], ["five six"]]
    assert layout == [("h", "Intro"), ("g", 0), ("g", 1), ("h", "Next"), ("g", 2)]


# ---------------------------------------------------------------------------
# concurrency.py
# ---------------------------------------------------------------------------


def test_acquire_llm_slot_none_cap_and_cancel() -> None:
    # None semaphore yields immediately.
    entered = False
    with concurrency._acquire_llm_slot(None):
        entered = True
    assert entered is True

    # Bounded semaphore enforces cap and releases cleanly.
    sem = threading.BoundedSemaphore(1)
    with concurrency._acquire_llm_slot(sem):
        assert sem.acquire(blocking=False) is False
    assert sem.acquire(blocking=False) is True
    sem.release()

    # Cancel event while waiting raises OperationCancelled.
    sem.acquire()
    cancel_ev = threading.Event()
    threading.Timer(0.03, cancel_ev.set).start()
    try:
        with pytest.raises(OperationCancelled):
            with concurrency._acquire_llm_slot(sem, cancel_event=cancel_ev):
                pass  # pragma: no cover
    finally:
        sem.release()

    # Cancel check while waiting raises OperationCancelled.
    sem.acquire()
    flag = threading.Event()
    threading.Timer(0.03, flag.set).start()

    def check() -> None:
        if flag.is_set():
            raise OperationCancelled("checked")

    try:
        with pytest.raises(OperationCancelled):
            with concurrency._acquire_llm_slot(sem, cancel_check=check):
                pass  # pragma: no cover
    finally:
        sem.release()


def test_run_cancellable_pool_parallel_abort_and_empty() -> None:
    abort_event = threading.Event()
    # Empty items is a no-op.
    concurrency.run_cancellable_pool(
        [],
        max_workers=2,
        worker=lambda k, v: v,
        on_complete=lambda k, f: None,
        check_cancelled=lambda: None,
        abort_event=abort_event,
    )
    assert not abort_event.is_set()

    # Parallel execution collects all results.
    results: dict[int, int] = {}

    def on_done(key: int, fut: Future[int]) -> None:
        results[key] = fut.result()

    concurrency.run_cancellable_pool(
        [(0, 10), (1, 20), (2, 30)],
        max_workers=3,
        worker=lambda _k, v: v * 2,
        on_complete=on_done,
        check_cancelled=lambda: None,
        abort_event=abort_event,
        first_item_headstart_s=0.002,
    )
    assert results == {0: 20, 1: 40, 2: 60}
    assert not abort_event.is_set()

    # Failure in on_complete sets abort_event and propagates.
    abort_err = threading.Event()

    def failing_worker(k: int, v: int) -> int:
        if k == 0:
            raise ValueError("boom")
        time.sleep(0.05)
        return v

    with pytest.raises(ValueError, match="boom"):
        concurrency.run_cancellable_pool(
            [(0, 1), (1, 2), (2, 3)],
            max_workers=3,
            worker=failing_worker,
            on_complete=lambda _k, fut: fut.result(),
            check_cancelled=lambda: None,
            abort_event=abort_err,
        )
    assert abort_err.is_set()


# ---------------------------------------------------------------------------
# WeaveContext / structural compatibility
# ---------------------------------------------------------------------------


def test_weave_context_and_bare_client_work_across_ingest(tmp_path: Path) -> None:
    en_es = get_pair("en-es")

    class _FakeLLMClient:
        model = "fake-cloud"
        is_local = False
        api_key = "sk-test"

        def complete_json(self, prompt: str, **_: Any) -> tuple[dict[str, Any], LLMResult]:
            if "choosing the vocabulary" in prompt:
                return (
                    {"items": [{"target": "la ventana", "gloss": "the window", "kind": "noun", "why": "key"}]},
                    LLMResult(text="{}", prompt_tokens=5, completion_tokens=5),
                )
            return (
                {"vocab": [{"term": "la ventana", "gloss": "the window", "examples": ["la ventana"]}], "grammar": []},
                LLMResult(text="{}", prompt_tokens=5, completion_tokens=5),
            )

        def complete(self, prompt: str, **_: Any) -> LLMResult:
            return LLMResult(text=_es_para("CTX"), prompt_tokens=10, completion_tokens=12)

    client = _FakeLLMClient()
    ctx = WeaveContext(client=client, pair=en_es)
    assert isinstance(ctx, WeaveClientContext)
    assert resolve_weave_context(ctx).client is client
    assert resolve_weave_context(types.SimpleNamespace(client=client, pair=en_es)).client is client
    assert resolve_weave_context(client, pair=en_es).client is client  # type: ignore[arg-type]

    focus = choose_focus_vocabulary(ctx, title="Test", text="Morning light enters the window.", pair=en_es)
    assert focus[0]["target"] == "la ventana"

    woven = weave_chunk(
        ctx,
        chunk="Morning light enters the open window while every reader notices the new language with calm focus.",
        focus=focus,
        target=scoring._measure(_es_para("CTX"), pair=en_es),
        pair=en_es,
    )
    assert woven.paragraphs

    vocab, _grammar = build_anchors(ctx, title="Test", woven="\n\n".join(woven.paragraphs), focus=focus, pair=en_es)
    assert vocab[0]["term"] == "la ventana"

    # Full import_article works with WeaveContext without importing or instantiating Tutor.
    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    body = "Morning light enters the open window while every reader notices the new language with calm focus. " * 12
    report = ingest.import_article(
        text=f"Context Test\n\n{body}",
        settings=settings,
        tutor=ctx,
        level_code="B1",
        ratio=0.38,
        pair=en_es,
    )
    assert report["paragraphs"] >= 1
    assert report["target_ratio"] > 0.0
    assert models._client_model(client) == "fake-cloud"


# ---------------------------------------------------------------------------
# Static AST invariants (zero app.tutor imports, weave.py < 300 LOC, CC < 15)
# ---------------------------------------------------------------------------


def _mccabe_complexity(node: ast.AST) -> int:
    cc = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp),
        ):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            cc += 1 + len(child.ifs)
    return cc


def test_ingest_has_zero_tutor_imports_and_meets_size_and_cc_targets() -> None:
    ingest_dir = Path(__file__).resolve().parents[1] / "app" / "ingest"
    assert ingest_dir.is_dir()

    for py_file in sorted(ingest_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "tutor" not in alias.name, f"{py_file.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    assert "tutor" not in node.module, f"{py_file.name} imports from {node.module}"

    weave_src = (ingest_dir / "weave.py").read_text(encoding="utf-8")
    assert len(weave_src.splitlines()) < 300, f"weave.py has {len(weave_src.splitlines())} lines (must be < 300)"

    for mod_name in ("weave.py", "pipeline.py", "scoring.py", "chunking.py", "concurrency.py", "salvage.py"):
        tree = ast.parse((ingest_dir / mod_name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _mccabe_complexity(node)
                assert cc < 15, f"{mod_name}:{node.name} has CC={cc} (must be < 15)"


# ---------------------------------------------------------------------------
# Wave 22A: Single-pass per-paragraph Viterbi counts and reassembly reuse
# ---------------------------------------------------------------------------


def _long_es_para(tag: str, *, spanish_heavy: bool = False) -> str:
    if spanish_heavy:
        return (
            f"Paragraph {tag} *por la mañana la luz entra suavemente por la ventana abierta* "
            "*mientras los lectores observan el idioma nuevo con mucha calma*. "
            "*Cada frase clara ayuda a comprender el texto completo sin perder el ritmo natural* "
            "and keeps the passage balanced across sentences."
        )
    return (
        f"Paragraph {tag} morning light enters *la ventana abierta* while every reader notices "
        "*el idioma nuevo* with calm focus across the room. "
        "Another clear sentence continues the story in steady prose with *una frase breve* "
        "so the paragraph comfortably clears the word floor."
    )


def test_measure_attempt_and_reassemble_call_parse_spans_once_per_paragraph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ingest import pipeline

    en_es = get_pair("en-es")
    grain = resolve_weave("chunk")
    paragraphs = [_long_es_para("1"), _long_es_para("2", spanish_heavy=True), _long_es_para("3")]

    orig_parse_spans = scoring.parse_spans
    call_count = 0

    def counting_parse_spans(*args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        return orig_parse_spans(*args, **kwargs)

    monkeypatch.setattr(scoring, "parse_spans", counting_parse_spans)

    metrics = scoring._measure_attempt_metrics(
        paragraphs, source_words=120, grain=grain, resolved=en_es
    )
    assert call_count == len(paragraphs)
    assert len(metrics.paragraph_counts) == len(paragraphs)

    chunk = models.WovenChunk(
        paragraphs=paragraphs,
        attempts=1,
        ratio=metrics.ratio,
        spread=metrics.spread,
        paragraph_counts=metrics.paragraph_counts,
    )

    # Reassembly must reuse paragraph_counts with zero additional parse_spans calls.
    call_count = 0
    out_items, woven_text, spread, _retained, _notes = pipeline._reassemble_woven_items(
        groups=[paragraphs],
        woven=[chunk],
        layout=[("h", "Intro"), ("g", 0)],
        whole="\n\n".join(paragraphs),
        target=metrics.ratio,
        grain=grain,
        pair=en_es,
    )
    assert call_count == 0
    assert out_items[0] == ("h", "Intro")
    assert woven_text == "\n\n".join(paragraphs)
    assert spread == pytest.approx(metrics.spread)


def test_spread_from_counts_matches_spread_in_chunk_and_sentence_modes() -> None:
    en_es = get_pair("en-es")
    paragraphs = [
        _long_es_para("A"),
        _long_es_para("B", spanish_heavy=True),
        'He said "a very long quoted sentence here in full with extra words to make it quote heavy."',
        "Short paragraph.",
    ]
    counts = [scoring._paragraph_counts(p, pair=en_es) for p in paragraphs]
    assert scoring._spread_from_counts(paragraphs, counts, pair=en_es, sentence_mode=False) == pytest.approx(
        scoring._spread(paragraphs, pair=en_es, sentence_mode=False)
    )
    assert scoring._spread_from_counts(
        paragraphs, counts, floor=30, pair=en_es, sentence_mode=True
    ) == pytest.approx(scoring._spread(paragraphs, floor=30, pair=en_es, sentence_mode=True))


def test_woven_chunk_cache_roundtrip_and_legacy_fallback() -> None:
    chunk = models.WovenChunk(
        paragraphs=["Para one.", "Para two."],
        attempts=2,
        ratio=0.4,
        spread=0.1,
        notes=["ok"],
        paragraph_counts=[(4, 10), (6, 15)],
    )
    serialized = chunk.to_dict()
    assert serialized["paragraph_counts"] == [[4, 10], [6, 15]]

    restored = models.WovenChunk.from_dict(serialized)
    assert restored.paragraph_counts == [(4, 10), (6, 15)]

    # Legacy cache entry without paragraph_counts defaults cleanly to None.
    legacy = models.WovenChunk.from_dict(
        {"paragraphs": ["Para one."], "attempts": 1, "ratio": 0.35, "spread": 0.0, "notes": []}
    )
    assert legacy.paragraph_counts is None

    # Malformed cache entries also fall back to None instead of raising.
    for bad in (
        "not-a-list",
        [[1]],
        [[1, 2, 3]],
        [["bad", 2]],
        [[True, 2]],
        [[-1, 2]],
        [[5, 3]],
    ):
        malformed = models.WovenChunk.from_dict({"paragraphs": ["Para one."], "paragraph_counts": bad})
        assert malformed.paragraph_counts is None


def test_reassemble_fallbacks_for_missing_mismatched_and_unwoven_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ingest import pipeline

    en_es = get_pair("en-es")
    grain = resolve_weave("chunk")
    p1 = _long_es_para("1")
    p2 = _long_es_para("2", spanish_heavy=True)
    p3 = _long_es_para("3")

    orig_parse_spans = scoring.parse_spans
    calls: list[str] = []

    def tracking_parse_spans(text: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(text)
        return orig_parse_spans(text, *args, **kwargs)

    monkeypatch.setattr(scoring, "parse_spans", tracking_parse_spans)

    # 1. Missing paragraph_counts (legacy cache / test double) -> recomputes for each paragraph.
    calls.clear()
    pipeline._reassemble_woven_items(
        groups=[[p1, p2]],
        woven=[models.WovenChunk(paragraphs=[p1, p2], ratio=0.4)],
        layout=[("g", 0)],
        whole=f"{p1}\n\n{p2}",
        target=0.4,
        grain=grain,
        pair=en_es,
    )
    assert len(calls) == 2

    # 2. Mismatched paragraph_counts length -> recomputes for each paragraph.
    calls.clear()
    pipeline._reassemble_woven_items(
        groups=[[p1, p2]],
        woven=[models.WovenChunk(paragraphs=[p1, p2], ratio=0.4, paragraph_counts=[(1, 2)])],
        layout=[("g", 0)],
        whole=f"{p1}\n\n{p2}",
        target=0.4,
        grain=grain,
        pair=en_es,
    )
    assert len(calls) == 2

    # 3. Empty result.paragraphs falls back to unwoven group and ignores stale paragraph_counts.
    calls.clear()
    pipeline._reassemble_woven_items(
        groups=[[p3]],
        woven=[models.WovenChunk(paragraphs=[], ratio=0.9, paragraph_counts=[(99, 100)])],
        layout=[("g", 0)],
        whole=p3,
        target=0.4,
        grain=grain,
        pair=en_es,
    )
    assert len(calls) == 1


def test_salvage_and_weave_chunk_populate_and_preserve_paragraph_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ingest import salvage

    en_es = get_pair("en-es")
    level = resolve_level("B1")
    grain = resolve_weave("chunk")
    p1 = _long_es_para("S1")
    p2 = _long_es_para("S2", spanish_heavy=True)

    # Salvage computes paragraph_counts once per salvaged paragraph and derives ratio from them.
    class _SalvageClient:
        model = "fake"

        def complete(self, prompt: str, **_: Any) -> LLMResult:
            return LLMResult(text=p1 if "S1" in prompt else p2)

    orig_parse_spans = scoring.parse_spans
    salvage_calls = 0

    def count_salvage_spans(*args: Any, **kwargs: Any) -> Any:
        nonlocal salvage_calls
        salvage_calls += 1
        return orig_parse_spans(*args, **kwargs)

    monkeypatch.setattr(scoring, "parse_spans", count_salvage_spans)

    salvage_result = models.WovenChunk(paragraphs=[])
    salvage._salvage_chunk_pieces(
        WeaveContext(client=_SalvageClient(), pair=en_es),
        wanted=["Source S1 paragraph.", "Source S2 paragraph."],
        focus=[],
        target=0.38,
        level=level,
        grain=grain,
        resolved=en_es,
        usage=None,
        progress=None,
        chunk_label="passage 1 of 1",
        mature_words=(),
        review_words=(),
        cancel_event=None,
        report=lambda _detail: None,
        result=salvage_result,
        last_llm_error=None,
        consecutive_llm_errors=0,
        single_slot_local=True,
    )
    assert salvage_calls == 2
    assert salvage_result.paragraph_counts is not None
    assert len(salvage_result.paragraph_counts) == 2
    assert salvage_result.ratio == pytest.approx(scoring._ratio_from_counts(salvage_result.paragraph_counts))

    # weave_chunk restores best_snapshot paragraph_counts when an earlier attempt beat later retries.
    attempt_outputs = [
        _long_es_para("BEST"),
        "Plain English only without any target words at all across the entire paragraph for testing.",
        "Plain English only without any target words at all across the entire paragraph for testing.",
    ]

    class _RetryClient:
        model = "fake"

        def __init__(self) -> None:
            self.idx = 0

        def complete(self, prompt: str, **_: Any) -> LLMResult:
            text = attempt_outputs[self.idx]
            self.idx += 1
            return LLMResult(text=text)

    woven = weave_chunk(
        WeaveContext(client=_RetryClient(), pair=en_es),
        chunk="Source English paragraph with enough words to evaluate weaving attempts cleanly.",
        focus=[],
        target=0.80,
        level=level,
        weave=grain,
        pair=en_es,
    )
    assert woven.paragraphs == [_long_es_para("BEST")]
    assert woven.paragraph_counts == [scoring._paragraph_counts(_long_es_para("BEST"), pair=en_es)]

