"""Tests for token-by-token SSE streaming in LLMClient, Tutor, and exercise routes."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.config import Settings
from app.llm import LLMClient, LLMError
from app.runtime import App
from app.tutor import Tutor

ROOT = Path(__file__).resolve().parents[3]


class _FakeHTTPResponse:
    def __init__(self, lines: list[bytes], content_type: str = "text/event-stream; charset=utf-8"):
        self._lines = lines
        self.headers = {"Content-Type": content_type}

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: Any) -> bool:
        return False

    def __iter__(self):
        return iter(self._lines)

    def read(self) -> bytes:
        return b"".join(self._lines)


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = "message"
    for line in text.splitlines():
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            events.append((event_name, json.loads(line[5:].strip())))
            event_name = "message"
    return events


def test_llm_stream_chat_yields_sse_deltas_and_strips_think(monkeypatch):
    lines = [
        b'data: {"choices":[{"delta":{"content":"<think>hidden"}}]}\n',
        b'data: {"choices":[{"delta":{"content":" thought</think>Hello "}}]}\n',
        b'data: {"choices":[{"delta":{"content":"world"}}]}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _FakeHTTPResponse(lines))
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo")
    chunks = list(client.stream_chat("sys", "hi"))
    assert chunks == ["Hello ", "world"]


def test_llm_stream_chat_falls_back_to_json_and_raises_on_error(monkeypatch):
    ok_body = json.dumps({"choices": [{"message": {"content": "Full reply"}}]}).encode()
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=None: _FakeHTTPResponse([ok_body], content_type="application/json"),
    )
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo")
    assert list(client.stream_chat("sys", "hi")) == ["Full reply"]

    err_lines = [b'data: {"error":{"message":"rate limit"}}\n']
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _FakeHTTPResponse(err_lines))
    with pytest.raises(LLMError, match="rate limit"):
        list(client.stream_chat("sys", "hi"))


def test_llm_stream_chat_downgrades_max_tokens_on_http_400_and_caches_cap(monkeypatch):
    import io
    import urllib.error

    seen_budgets: list[int] = []

    def fake_urlopen(req, timeout=None):
        body = json.loads(req.data.decode("utf-8"))
        seen_budgets.append(body["max_tokens"])
        if body["max_tokens"] > 4096:
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                hdrs={},
                fp=io.BytesIO(b'{"error":{"message":"max_tokens must be <= 4096"}}'),
            )
        lines = [
            b'data: {"choices":[{"delta":{"content":"capped ok"}}]}\n',
            b"data: [DONE]\n",
        ]
        return _FakeHTTPResponse(lines)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo")
    assert list(client.stream_chat("sys", "hi", max_tokens=12000)) == ["capped ok"]
    assert seen_budgets == [12000, 4096]

    # Subsequent calls reuse the learned cap immediately without another 400 round-trip.
    assert list(client.stream_chat("sys", "again", max_tokens=12000)) == ["capped ok"]
    assert seen_budgets == [12000, 4096, 4096]


def test_llm_stream_chat_propagates_operation_cancelled_and_enforces_size_limit(monkeypatch):
    from app.errors import OperationCancelled
    from app.llm import MAX_LLM_RESPONSE_BYTES

    class CustomCancelled(OperationCancelled):
        pass

    def cancel_urlopen(req, timeout=None):
        raise CustomCancelled("stream aborted")

    monkeypatch.setattr("urllib.request.urlopen", cancel_urlopen)
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo")
    with pytest.raises(CustomCancelled, match="stream aborted"):
        list(client.stream_chat("sys", "hi"))

    oversized = b'{"choices":[{"message":{"content":"' + (b"a" * (MAX_LLM_RESPONSE_BYTES + 128)) + b'"}}]}'
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=None: _FakeHTTPResponse([oversized], content_type="application/json"),
    )
    with pytest.raises(LLMError, match="4 MiB"):
        list(client.stream_chat("sys", "hi"))


def test_explain_and_translate_stream_routes_and_caching(tmp_path: Path):
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        api_app = create_app(application)
        client = TestClient(api_app)
        headers = {"X-Diglota-Request": "1"}

        resp_off = client.post("/api/explain/stream", json={"text": "hola", "sentence": "Hola mundo."}, headers=headers)
        assert resp_off.status_code == 503

        calls = {"explain": 0, "translate": 0}

        class _StubClient:
            def stream_chat(self, system, user, **kwargs):
                if "Translate this sentence" in user:
                    calls["translate"] += 1
                    yield "Hello "
                    yield "world."
                else:
                    calls["explain"] += 1
                    yield "- **Means:** "
                    yield "hello"

        application.tutor = Tutor(_StubClient(), pair=application.active_pair)

        r1 = client.post("/api/explain/stream", json={"text": "hola", "sentence": "Hola mundo."}, headers=headers)
        assert r1.status_code == 200
        assert "text/event-stream" in r1.headers["content-type"]
        ev1 = _parse_sse(r1.text)
        assert [e[0] for e in ev1] == ["delta", "delta", "done"]
        assert ev1[-1][1] == {"explanation": "- **Means:** hello", "cached": False}
        assert calls["explain"] == 1

        r2 = client.post("/api/explain/stream", json={"text": "hola", "sentence": "Hola mundo."}, headers=headers)
        ev2 = _parse_sse(r2.text)
        assert ev2[-1][1] == {"explanation": "- **Means:** hello", "cached": True}
        assert calls["explain"] == 1

        t1 = client.post(
            "/api/translate/stream",
            json={"text": "Hola mundo.", "target": "English"},
            headers=headers,
        )
        assert t1.status_code == 200
        tev1 = _parse_sse(t1.text)
        assert [e[0] for e in tev1] == ["delta", "delta", "done"]
        assert tev1[-1][1] == {"translation": "Hello world.", "target": "English", "cached": False}
        assert calls["translate"] == 1

        t2 = client.post(
            "/api/translate/stream",
            json={"text": "Hola mundo.", "target": "English"},
            headers=headers,
        )
        tev2 = _parse_sse(t2.text)
        assert tev2[-1][1] == {"translation": "Hello world.", "target": "English", "cached": True}
        assert calls["translate"] == 1
    finally:
        application.store.close()


def test_overlays_sse_coalesces_deltas_per_frame_and_cancels_cleanly() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")

    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

let rafSeq = 0;
const rafQueue = new Map();
globalThis.requestAnimationFrame = (fn) => {
  const id = ++rafSeq;
  rafQueue.set(id, fn);
  return id;
};
globalThis.cancelAnimationFrame = (id) => {
  rafQueue.delete(id);
};

let layoutReads = 0;
const domWrites = { explain: 0, stream: 0, translate: 0 };
const elements = new Map();

function makeEl(id) {
  const el = {
    id,
    hidden: false,
    style: {},
    _innerHTML: '',
    _textContent: '',
    offsetWidth: 340,
    offsetHeight: 220,
    attrs: new Map(),
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) {
      this._innerHTML = String(v);
      if (id === 'pop-explain-out') domWrites.explain += 1;
      if (id === 'pop-stream-out') domWrites.stream += 1;
      if (id === 'pop-body') {
        if (this._innerHTML.includes('id="pop-stream-out"')) makeEl('pop-stream-out');
        if (this._innerHTML.includes('id="pop-trans-out"')) makeEl('pop-trans-out');
      }
    },
    get textContent() { return this._textContent; },
    set textContent(v) {
      this._textContent = String(v);
      if (id === 'pop-trans-out') domWrites.translate += 1;
    },
    insertAdjacentHTML(_pos, html) {
      this._innerHTML += String(html);
      if (String(html).includes('id="pop-explain-out"')) makeEl('pop-explain-out');
    },
    setAttribute(k, v) { this.attrs.set(k, String(v)); },
    removeAttribute(k) { this.attrs.delete(k); },
    addEventListener() {},
    remove() { elements.delete(id); },
    focus() {},
    querySelector(sel) {
      if (sel.startsWith('#')) return elements.get(sel.slice(1)) || null;
      return null;
    },
    getBoundingClientRect() {
      layoutReads += 1;
      return { left: 100, top: 120, bottom: 140, right: 180, width: 80, height: 20 };
    },
  };
  elements.set(id, el);
  return el;
}

['popover', 'pop-term', 'pop-sub', 'pop-body', 'pop-actions', 'live-polite', 'live-assertive', 'topbar'].forEach(makeEl);

globalThis.window = { scrollX: 0, scrollY: 0, innerWidth: 1280, innerHeight: 800, addEventListener() {}, dispatchEvent() {} };
globalThis.document = {
  body: { classList: { contains: () => false } },
  documentElement: { lang: 'en' },
  getElementById: (id) => elements.get(id) || null,
  querySelector: (sel) => {
    if (sel.startsWith('#')) return elements.get(sel.slice(1)) || null;
    if (sel === '.topbar') return elements.get('topbar');
    return null;
  },
  querySelectorAll: () => [],
};

function makeSseResponse(chunks, { donePayload = null, holdBeforeDone = null } = {}) {
  const enc = new TextEncoder();
  let index = 0;
  let sentDone = false;
  return {
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'text/event-stream; charset=utf-8' }),
    body: {
      getReader() {
        return {
          async read() {
            if (index < chunks.length) {
              const batch = chunks.slice(index).map((c) => `event: delta\ndata: ${JSON.stringify({ text: c })}\n\n`).join('');
              index = chunks.length;
              return { value: enc.encode(batch), done: false };
            }
            if (holdBeforeDone && !sentDone) await holdBeforeDone();
            if (!sentDone && donePayload) {
              sentDone = true;
              const frame = `event: done\ndata: ${JSON.stringify(donePayload)}\n\n`;
              return { value: enc.encode(frame), done: false };
            }
            return { value: undefined, done: true };
          },
          releaseLock() {},
        };
      },
    },
  };
}

const overlays = await importLocal('packages/ui/static/js/components/overlays.js');
const anchor = {
  getBoundingClientRect() {
    layoutReads += 1;
    return { left: 100, top: 120, bottom: 140, right: 180, width: 80, height: 20 };
  },
};

// 1. Burst of 100 delta chunks in explainPassage -> 1 scheduled rAF render + 1 placePopover, then sync onDone flush.
let releaseDone;
let markDeltasDelivered;
const deltasDelivered = new Promise((r) => { markDeltasDelivered = r; });
const hold = () => {
  markDeltasDelivered();
  return new Promise((r) => { releaseDone = r; });
};
const hundred = Array.from({ length: 100 }, (_, i) => `tok${i} `);
globalThis.fetch = async () => makeSseResponse(hundred, {
  donePayload: { explanation: 'Final explanation' },
  holdBeforeDone: hold,
});

overlays.showLookupPanel('hola', anchor, '');
rafQueue.clear();
domWrites.explain = 0;
layoutReads = 0;
const p1 = overlays.explainPassage('hola', 'Hola mundo.', anchor);
await deltasDelivered;

assert.equal(rafQueue.size, 1, '100 deltas within a frame must schedule only 1 rAF');
assert.equal(domWrites.explain, 0, 'no delta DOM write before rAF fires');
const readsBeforeRaf = layoutReads;

// Flush the single animation frame.
const [[fid1, cb1]] = [...rafQueue.entries()];
rafQueue.delete(fid1);
cb1();
assert.equal(domWrites.explain, 1, 'single rAF must perform exactly 1 DOM write for 100 deltas');
assert.ok(layoutReads > readsBeforeRaf, 'placePopover must run once in the rAF callback');
assert.ok(elements.get('pop-explain-out').innerHTML.includes('tok99'));

// Now release done -> renders final text synchronously.
releaseDone();
await p1;
assert.ok(elements.get('pop-explain-out').innerHTML.includes('Final explanation'));

// 2. streamSelectionExplain: 100 deltas + immediate done in same stream -> cancels queued rAF, renders final synchronously.
globalThis.fetch = async () => makeSseResponse(hundred, {
  donePayload: { explanation: 'Immediate cached explanation' },
});
domWrites.stream = 0;
rafQueue.clear();
await overlays.streamSelectionExplain('hola mundo', anchor);
assert.equal(rafQueue.size, 0, 'onDone must cancel any queued rAF');
assert.equal(domWrites.stream, 0, 'queued delta frame must not run after immediate onDone');
assert.ok(elements.get('pop-body').innerHTML.includes('Immediate cached explanation'));

// 3. streamSelectionTranslate: closePopover mid-stream cancels queued rAF so stale text never writes.
let releaseTrans;
let markTransDelivered;
const transDelivered = new Promise((r) => { markTransDelivered = r; });
const holdTrans = () => {
  markTransDelivered();
  return new Promise((r) => { releaseTrans = r; });
};
globalThis.fetch = async () => makeSseResponse(hundred, {
  donePayload: { translation: 'Hello world' },
  holdBeforeDone: holdTrans,
});
domWrites.translate = 0;
rafQueue.clear();
const p3 = overlays.streamSelectionTranslate('hola', 'English', anchor);
await transDelivered;
assert.equal(rafQueue.size, 1, 'translate deltas must queue 1 rAF');
overlays.closePopover({ restore: false });
assert.equal(rafQueue.size, 0, 'closePopover must cancel queued rAF');
releaseTrans();
await p3;
assert.equal(domWrites.translate, 0, 'closed popover must never receive late delta writes');
process.exit(0);
"""
    res = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, f"Node SSE test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_think_stream_filter_boundary_cases_and_strip_thinking_unclosed() -> None:
    from app.llm.thinking import _strip_thinking, _ThinkStreamFilter

    # Empty feed returns empty string
    flt = _ThinkStreamFilter()
    assert flt.feed("") == ""

    # Short non-<think tag (<b) emits '<' and continues
    assert flt.feed("<b") + flt.flush() == "<b"

    # Tag sharing '<think' prefix followed by non-space/non-'>' (<thinkx>) is NOT a think block
    flt2 = _ThinkStreamFilter()
    assert flt2.feed("<thinkx>hello</thinkx>") + flt2.flush() == "<thinkx>hello</thinkx>"

    # <think attr="1"> split across chunks before closing '>'
    flt3 = _ThinkStreamFilter()
    out = []
    for piece in ("Hi ", "<thi", "nk ", 'mode="deep"', ">secret", "</thi", "nk> there"):
        out.append(flt3.feed(piece))
    out.append(flt3.flush())
    assert "".join(out) == "Hi  there"

    # Unclosed <think> block flushed cleanly returns empty string
    flt4 = _ThinkStreamFilter()
    assert flt4.feed("Visible ") == "Visible "
    assert flt4.feed("<think>still thinking...") == ""
    assert flt4.flush() == ""

    # _strip_thinking strips unclosed <think> fallback cleanly
    assert _strip_thinking("Answer here <think>trailing unclosed reasoning") == "Answer here"
    assert _strip_thinking("<think mode='fast'>only reasoning") == ""


def test_lookup_popover_clamps_scrolled_static_headers() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")

    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

let isReading = true;
let headerPosition = 'static';
const readerBar = {
  id: 'reader-bar',
  hidden: false,
  rect: { top: -136, bottom: -40, height: 96 },
  getBoundingClientRect() { return this.rect; },
};
const topbar = {
  id: 'topbar',
  hidden: false,
  rect: { top: -100, bottom: -36, height: 64 },
  getBoundingClientRect() { return this.rect; },
};
const pop = {
  id: 'popover',
  hidden: false,
  offsetWidth: 300,
  offsetHeight: 200,
  style: {},
};

globalThis.window = {
  scrollX: 0,
  scrollY: 300,
  innerWidth: 390,
  innerHeight: 420,
  getComputedStyle: () => ({ position: headerPosition }),
  addEventListener() {},
  dispatchEvent() {},
};
globalThis.document = {
  body: { classList: { contains: (cls) => cls === 'is-reading' && isReading } },
  documentElement: { lang: 'en' },
  querySelector(sel) {
    if (sel === '#reader-bar') return readerBar;
    if (sel === '.topbar') return topbar;
    if (sel === '#popover') return pop;
    return null;
  },
  querySelectorAll: () => [],
};

const { currentHeaderHeight, placePopover } = await importLocal('packages/ui/static/js/components/lookup-popover.js');

// 1. Scrolled off-screen static .reader-bar -> height clamps to 0, enabling upward flip on short mobile viewport.
assert.equal(currentHeaderHeight(), 0);
const lowAnchor = {
  getBoundingClientRect: () => ({ left: 40, top: 230, bottom: 254, right: 120, width: 80, height: 24 }),
};
placePopover(pop, lowAnchor);
// 230 - 200 - 8 = 22 > 0 + 10, so popover flips cleanly above the word at scrollY + 22 = 322.
assert.equal(pop.style.top, '322px');

// 2. Partially visible static .reader-bar -> clamps to visible bottom (28px) and respects minTop.
readerBar.rect = { top: -68, bottom: 28, height: 96 };
assert.equal(currentHeaderHeight(), 28);
const highAnchor = {
  getBoundingClientRect: () => ({ left: 40, top: 220, bottom: 244, right: 120, width: 80, height: 24 }),
};
placePopover(pop, highAnchor);
// 220 - 200 - 8 = 12 <= 28 + 10, so upward flip is blocked; maxTop = 300 + 420 - 200 - 12 = 508.
assert.equal(pop.style.top, '508px');
// And an anchor near the top clamps minTop to scrollY + 28 + 10 = 338 (below visible header edge).
const topAnchor = {
  getBoundingClientRect: () => ({ left: 40, top: 10, bottom: 24, right: 120, width: 80, height: 14 }),
};
placePopover(pop, topAnchor);
assert.equal(pop.style.top, '338px');

// 3. Static .topbar outside reading mode -> clamps off-screen and partially visible heights.
isReading = false;
topbar.rect = { top: -100, bottom: -36, height: 64 };
assert.equal(currentHeaderHeight(), 0);
topbar.rect = { top: -40, bottom: 24, height: 64 };
assert.equal(currentHeaderHeight(), 24);

// 4. Sticky and fixed desktop headers -> always return full height even if rect.bottom is small.
headerPosition = 'sticky';
isReading = true;
readerBar.rect = { top: 0, bottom: 96, height: 96 };
assert.equal(currentHeaderHeight(), 96);
placePopover(pop, lowAnchor);
// 230 - 200 - 8 = 22 <= 96 + 10, so sticky header blocks upward flip and clamps to maxTop (508px).
assert.equal(pop.style.top, '508px');

headerPosition = 'fixed';
isReading = false;
topbar.rect = { top: 0, bottom: 64, height: 64 };
assert.equal(currentHeaderHeight(), 64);

// 5. Missing window.getComputedStyle -> safely falls back to raw header height.
delete globalThis.window.getComputedStyle;
isReading = true;
readerBar.rect = { top: -136, bottom: -40, height: 96 };
assert.equal(currentHeaderHeight(), 96);

process.exit(0);
"""
    res = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, f"Node static-header popover test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_explain_cache_key_normalizes_sentence_and_isolates_contexts(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from app.cache_keys import PROMPT_VERSION, explain_cache_key

    assert PROMPT_VERSION["explain"] == 3

    # Empty and whitespace-only sentences normalize identically.
    k_empty = explain_cache_key("banco", "", None, pair="en-es")
    k_blank = explain_cache_key("banco", "   \n\t  ", "", pair="en-es")
    assert k_empty == k_blank
    assert k_empty.startswith("explain:v3:")

    # Whitespace/case differences normalize identically; distinct sentences differ.
    k_s1 = explain_cache_key("banco", "  Me siento en el   BANCO. ", None, pair="en-es")
    k_s1_norm = explain_cache_key("BANCO", "me siento en el banco.", "", pair="en-es")
    k_s2 = explain_cache_key("banco", "Voy al banco hoy.", None, pair="en-es")
    assert k_s1 == k_s1_norm
    assert k_s1 != k_s2

    # Colons and 4000-character sentences stay compact and delimiter-safe.
    long_sentence = ("a:b:c " * 666).strip()[:4000]
    k_long = explain_cache_key("a", long_sentence, "why?", pair="en-es")
    assert len(k_long.split(":")) == 5
    assert len(k_long.split(":")[3]) == 24

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        client = TestClient(create_app(application))
        headers = {"X-Diglota-Request": "1"}
        calls = {"complete": 0, "stream": 0}

        class _ContextAwareStubClient:
            def complete(self, prompt, *, system="", **kwargs):
                calls["complete"] += 1
                if "parque" in prompt:
                    return SimpleNamespace(text="- **Means:** park bench.")
                return SimpleNamespace(text="- **Means:** financial bank.")

            def stream_chat(self, system, user, **kwargs):
                calls["stream"] += 1
                if "parque" in user:
                    yield "- **Means:** "
                    yield "park bench (stream)."
                else:
                    yield "- **Means:** "
                    yield "financial bank (stream)."

        application.tutor = Tutor(_ContextAwareStubClient(), pair=application.active_pair)

        # Distinct sentences for the same word must NOT collide in cache.
        r_bench = client.post(
            "/api/explain",
            json={"text": "banco", "sentence": "Me siento en el banco del parque."},
            headers=headers,
        )
        assert r_bench.status_code == 200
        assert r_bench.json()["explanation"] == "- **Means:** park bench."
        assert calls["complete"] == 1

        r_bank = client.post(
            "/api/explain",
            json={"text": "banco", "sentence": "Voy al banco para abrir una cuenta."},
            headers=headers,
        )
        assert r_bank.status_code == 200
        assert r_bank.json()["explanation"] == "- **Means:** financial bank."
        assert calls["complete"] == 2

        # Same sentence with different casing/whitespace hits cache without calling tutor.
        r_bench_hit = client.post(
            "/api/explain",
            json={"text": " BANCO ", "sentence": "  me siento   en el BANCO del parque. "},
            headers=headers,
        )
        assert r_bench_hit.status_code == 200
        assert r_bench_hit.json()["explanation"] == "- **Means:** park bench."
        assert calls["complete"] == 2

        # Shared cache between /api/explain and /api/explain/stream.
        r_stream_hit = client.post(
            "/api/explain/stream",
            json={"text": "banco", "sentence": "Me siento en el banco del parque."},
            headers=headers,
        )
        assert r_stream_hit.status_code == 200
        ev_hit = _parse_sse(r_stream_hit.text)
        assert ev_hit[-1][1] == {"explanation": "- **Means:** park bench.", "cached": True}
        assert calls["stream"] == 0

        # Stream miss populates cache read by /api/explain.
        r_stream_new = client.post(
            "/api/explain/stream",
            json={"text": "banco", "sentence": "El banco del parque está mojado."},
            headers=headers,
        )
        assert r_stream_new.status_code == 200
        ev_new = _parse_sse(r_stream_new.text)
        assert ev_new[-1][1] == {"explanation": "- **Means:** park bench (stream).", "cached": False}
        assert calls["stream"] == 1

        r_explain_from_stream = client.post(
            "/api/explain",
            json={"text": "banco", "sentence": "  el banco del parque está mojado. "},
            headers=headers,
        )
        assert r_explain_from_stream.status_code == 200
        assert r_explain_from_stream.json()["explanation"] == "- **Means:** park bench (stream)."
        assert calls["complete"] == 2
    finally:
        application.store.close()


def test_unconfigured_tutor_messages_direct_to_settings_without_env_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LOOKUP_LLM_BASE_URL",
        "LOOKUP_LLM_API_KEY",
        "LOOKUP_LLM_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        assert application.tutor is None
        assert application.lookup_tutor is None

        # Deep lookup without a tutor must not falsely say the word is not in the glossary.
        deep_result = application.lookup_service.resolve_word(
            "hola", "Hola mundo.", None, deep=True
        )
        assert deep_result.get("error")
        assert "Settings" in deep_result["error"]
        assert "not in the glossary" not in deep_result["error"]
        for env_name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
            assert env_name not in deep_result["error"]

        # /api/explain and /api/explain/stream 503 messages must direct to Settings without env vars.
        client = TestClient(create_app(application))
        headers = {"X-Diglota-Request": "1"}
        for endpoint in ("/api/explain", "/api/explain/stream"):
            resp = client.post(
                endpoint,
                json={"text": "hola", "sentence": "Hola mundo."},
                headers=headers,
            )
            assert resp.status_code == 503
            detail = resp.json()["detail"]
            assert "Settings" in detail
            for env_name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
                assert env_name not in detail
    finally:
        application.store.close()



