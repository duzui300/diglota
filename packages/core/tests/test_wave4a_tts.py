"""Tests for Wave 4A: Resilient Web Speech, run-aware bilingual scheduler, and pluggable TTS proxy."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.net import HttpResponse
from app.runtime import App
from app.tts import TTSDiskCache, synthesize_speech


ROOT = Path(__file__).resolve().parents[3]


def _make_client(tmp_path: Path) -> tuple[TestClient, App]:
    settings = Settings(
        corpus_dir=ROOT / "corpus",
        data_dir=tmp_path / "data",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        tts_provider="browser",
        tts_base_url="",
        tts_api_key="",
        tts_model="",
        tts_voices="",
    )
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    return client, application


def test_tts_disk_cache_lru_hit_miss_eviction_and_clear(tmp_path: Path):
    # Minimum max_bytes is 64 KB
    cache = TTSDiskCache(tmp_path / "tts_cache", max_bytes=64 * 1024)
    assert cache.get("missing") is None

    chunk_a = b"A" * (30 * 1024)
    chunk_b = b"B" * (30 * 1024)
    chunk_c = b"C" * (30 * 1024)

    p_a = cache.put("key_a", chunk_a, "audio/mpeg")
    # Make key_a noticeably older than key_b
    old_ts = time.time() - 120
    os.utime(p_a, (old_ts, old_ts))

    p_b = cache.put("key_b", chunk_b, "audio/mpeg")
    mid_ts = time.time() - 60
    os.utime(p_b, (mid_ts, mid_ts))

    # Access key_a so key_b becomes the least-recently-used entry
    hit_a = cache.get("key_a")
    assert hit_a == (chunk_a, "audio/mpeg")

    # Inserting key_c exceeds 64 KB -> key_b should be evicted, key_a kept
    cache.put("key_c", chunk_c, "audio/mpeg")
    assert cache.get("key_b") is None
    assert cache.get("key_a") is not None
    assert cache.get("key_c") is not None

    stats = cache.stats()
    assert stats["files"] == 2
    assert stats["bytes"] == 60 * 1024

    cleared = cache.clear()
    assert cleared["cleared_files"] == 2
    assert cache.stats()["files"] == 0


def test_tts_settings_masking_origin_clear_and_voices(tmp_path: Path):
    client, _app = _make_client(tmp_path)

    res = client.get("/api/settings")
    assert res.status_code == 200
    assert res.json()["tts"]["provider"] == "browser"
    assert res.json()["tts"]["ready"] is True

    # Save OpenAI TTS with API key and per-pair voice override
    res = client.post(
        "/api/settings",
        json={
            "tts_provider": "openai",
            "tts_base_url": "https://api.openai.com/v1",
            "tts_model": "tts-1",
            "tts_api_key": "sk-secret-tts-key-9999",
            "tts_voices": {"en-es": {"target": "nova", "base": "alloy"}},
        },
    )
    assert res.status_code == 200
    tts = res.json()["tts"]
    assert tts["provider"] == "openai"
    assert tts["ready"] is True
    assert tts["key_set"] is True
    assert "sk-secret-tts-key-9999" not in str(tts)
    assert tts["key_hint"] == "sk-…9999"
    assert tts["voices"] == {"en-es": {"target": "nova", "base": "alloy"}}

    # Switching to a different origin without supplying a key clears the old key
    res2 = client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
        },
    )
    assert res2.status_code == 200
    tts2 = res2.json()["tts"]
    assert tts2["provider"] == "kokoro"
    assert tts2["local"] is True
    assert tts2["ready"] is True  # localhost does not require API key
    assert tts2["key_set"] is False


def test_tts_speak_caches_on_disk_and_voices_and_test_routes(tmp_path: Path):
    client, _app = _make_client(tmp_path)

    # Configure local Kokoro-FastAPI endpoint (no key required)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {"en-es": {"target": "ef_dora"}},
        },
    )

    fake_audio = b"ID3-fake-mp3-audio-bytes"
    upstream_calls = []

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        upstream_calls.append((method, url, body))
        if url.endswith("/audio/voices"):
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=b'{"voices": ["ef_dora", "af_heart"]}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=fake_audio,
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        # 1. GET /api/tts/voices discovers remote voices
        v_res = client.get("/api/tts/voices")
        assert v_res.status_code == 200
        v_data = v_res.json()
        assert v_data["provider"] == "kokoro"
        assert [v["id"] for v in v_data["voices"]] == ["ef_dora", "af_heart"]

        # 2. First POST /api/tts/speak is a cache miss -> hits upstream
        s1 = client.post("/api/tts/speak", json={"text": "Hola mundo", "role": "target", "speed": 1.0})
        assert s1.status_code == 200
        assert s1.content == fake_audio
        assert s1.headers["x-tts-cache"] == "miss"
        speak_calls_after_first = [c for c in upstream_calls if c[1].endswith("/audio/speech")]
        assert len(speak_calls_after_first) == 1

        # 3. Second identical POST /api/tts/speak is a cache hit -> zero new upstream calls
        s2 = client.post("/api/tts/speak", json={"text": "Hola mundo", "role": "target", "speed": 1.0})
        assert s2.status_code == 200
        assert s2.content == fake_audio
        assert s2.headers["x-tts-cache"] == "hit"
        speak_calls_after_second = [c for c in upstream_calls if c[1].endswith("/audio/speech")]
        assert len(speak_calls_after_second) == 1

        # 4. POST /api/tts/test synthesizes a sample
        t_res = client.post(
            "/api/tts/test",
            json={"provider": "kokoro", "base_url": "http://localhost:8880/v1", "model": "kokoro"},
        )
        assert t_res.status_code == 200
        assert t_res.content == fake_audio
        assert "x-tts-latency-ms" in t_res.headers

        # 5. Clear cache empties disk cache
        c_res = client.post("/api/tts/cache/clear")
        assert c_res.status_code == 200
        assert c_res.json()["cleared_files"] == 1

    # Missing API key on remote cloud URL returns 400
    bad_test = client.post(
        "/api/tts/test",
        json={"provider": "openai", "base_url": "https://api.openai.com/v1", "model": "tts-1"},
    )
    assert bad_test.status_code == 400


def test_wave4a_js_speech_and_language_regressions():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    script = """
import assert from 'node:assert/strict';

const storage = new Map();
globalThis.localStorage = {
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => storage.set(k, String(v)),
  removeItem: (k) => storage.delete(k),
};

class FakeClassList {
  constructor(initial = []) { this.set = new Set(initial); }
  add(...cls) { cls.forEach((c) => this.set.add(c)); }
  remove(...cls) { cls.forEach((c) => this.set.delete(c)); }
  toggle(c, force) {
    const on = force === undefined ? !this.set.has(c) : Boolean(force);
    if (on) this.set.add(c); else this.set.delete(c);
    return on;
  }
  contains(c) { return this.set.has(c); }
}

class FakeEl {
  constructor(tag, classes = [], text = '', children = []) {
    this.tagName = tag.toUpperCase();
    this.classList = new FakeClassList(classes);
    this._text = text;
    this.children = children;
    this.dataset = {};
    this.attrs = {};
  }
  get textContent() {
    if (this.children.length) return this.children.map((c) => c.textContent).join('');
    return this._text;
  }
  set textContent(v) { this._text = String(v); this.children = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  querySelectorAll(sel) {
    const out = [];
    const wantClasses = sel.split(',').map((s) => s.trim()).filter(Boolean);
    const matches = (el) => wantClasses.some((s) => {
      if (s.startsWith('.')) return el.classList.contains(s.slice(1));
      return el.tagName.toLowerCase() === s.toLowerCase();
    });
    const walk = (node) => {
      for (const ch of node.children) {
        if (matches(ch)) out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
  cloneNode() {
    const clonedChildren = this.children.map((c) => c.cloneNode(true));
    const clone = new FakeEl(this.tagName, [...this.classList.set], this._text, clonedChildren);
    clone.remove = () => { clone._removed = true; };
    return clone;
  }
  scrollIntoView() {}
}

// Patch extractPlainText compatibility: cloneNode + remove()
const origClone = FakeEl.prototype.cloneNode;
FakeEl.prototype.cloneNode = function cloneNode() {
  const clonedChildren = this.children.map((c) => c.cloneNode(true));
  const clone = new FakeEl(this.tagName, [...this.classList.set], this._text, clonedChildren);
  const attachRemove = (parent) => {
    parent.children.forEach((ch) => {
      ch.remove = () => {
        const idx = parent.children.indexOf(ch);
        if (idx >= 0) parent.children.splice(idx, 1);
      };
      attachRemove(ch);
    });
  };
  attachRemove(clone);
  return clone;
};

const toasts = [];
const toastHost = {
  append(el) { toasts.push({ text: el.textContent, kind: el.className }); },
};

const proseSentences = [];
globalThis.document = {
  body: { classList: new FakeClassList(), appendChild() {} },
  documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
  getElementById: () => null,
  querySelector: (sel) => (sel === '#toasts' ? toastHost : null),
  querySelectorAll: (sel) => (sel === '#prose .sent' ? proseSentences : []),
  createElement: (tag) => ({
    tagName: tag.toUpperCase(),
    className: '',
    textContent: '',
    style: {},
    setAttribute() {},
    remove() {},
  }),
};

globalThis.SpeechSynthesisUtterance = class {
  constructor(text) {
    this.text = text;
    this.lang = '';
    this.voice = null;
    this.rate = 1;
    this.onend = null;
    this.onerror = null;
    this.onboundary = null;
  }
};

let voices = [];
let speaking = false;
let pending = false;
let cancelCount = 0;
const spoken = [];
const synthListeners = new Map();
const winListeners = new Map();

globalThis.window = {
  addEventListener(evt, fn) {
    if (!winListeners.has(evt)) winListeners.set(evt, []);
    winListeners.get(evt).push(fn);
  },
  dispatchEvent(evt) {
    for (const fn of winListeners.get(evt.type) || []) fn(evt);
  },
  speechSynthesis: {
    get speaking() { return speaking; },
    get pending() { return pending; },
    paused: false,
    getVoices: () => voices,
    cancel: () => { cancelCount += 1; speaking = false; pending = false; },
    pause: () => {},
    resume: () => {},
    speak: (u) => {
      speaking = true;
      spoken.push(u);
    },
    addEventListener(evt, fn) {
      if (!synthListeners.has(evt)) synthListeners.set(evt, []);
      synthListeners.get(evt).push(fn);
    },
    removeEventListener(evt, fn) {
      const list = synthListeners.get(evt) || [];
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
  },
};

const {
  pickVoiceFor,
  setLanguagePair,
  setVoiceOverride,
} = await import('./packages/ui/static/js/lib/language.js');
const {
  RATE_STEPS,
  chunkTextForSpeech,
  getActiveUtterance,
  initSpeech,
  pauseReading,
  readAloud,
  reader,
  refreshVoices,
  resolveSpeakRole,
  resumeReading,
  sentenceRuns,
  speak,
  stepReadRate,
} = await import('./packages/ui/static/js/lib/speech.js');

// 1. RATE_STEPS expanded
assert.deepEqual(RATE_STEPS, [0.6, 0.75, 0.9, 1.0, 1.2, 1.5]);

// 2. pickVoiceFor quality ranking & per-pair override
const testVoices = [
  { name: 'Spanish Compact', lang: 'es-ES', voiceURI: 'es-compact', localService: true },
  { name: 'Microsoft Dalia Online (Natural)', lang: 'es-MX', voiceURI: 'es-mx-natural', localService: false },
  { name: 'English Compact', lang: 'en-US', voiceURI: 'en-compact', localService: true },
  { name: 'Microsoft Aria Online (Natural)', lang: 'en-US', voiceURI: 'en-us-natural', localService: false },
];
assert.equal(pickVoiceFor(testVoices, 'target').voiceURI, 'es-mx-natural');
assert.equal(pickVoiceFor(testVoices, 'base').voiceURI, 'en-us-natural');
setVoiceOverride('target', 'es-compact');
assert.equal(pickVoiceFor(testVoices, 'target').voiceURI, 'es-compact');
setVoiceOverride('target', '');

// 3. Lazy voiceschanged resolution on cold load
initSpeech();
voices = [];
speak('hola');
assert.equal(spoken.length, 0); // waiting for voiceschanged
voices = testVoices;
for (const fn of [...(synthListeners.get('voiceschanged') || [])]) fn();
await new Promise((r) => setTimeout(r, 15));
assert.equal(spoken.length, 1);
assert.equal(spoken[0].voice.voiceURI, 'es-mx-natural');
assert.equal(getActiveUtterance(), spoken[0]); // retained against GC
spoken[0].onend();
assert.equal(getActiveUtterance(), null); // released on onend

// 4. Deferred cancel when speaking is active
speaking = true;
const beforeSpeak = spoken.length;
speak('buenos días');
assert.equal(spoken.length, beforeSpeak); // deferred until macrotask
await new Promise((r) => setTimeout(r, 60));
assert.equal(spoken.length, beforeSpeak + 1);
assert.equal(spoken[spoken.length - 1].text, 'buenos días');
spoken[spoken.length - 1].onend();

// 5. speak('auto') role resolution + reader.rate
assert.equal(resolveSpeakRole('el perro corre', 'auto'), 'target');
assert.equal(resolveSpeakRole('the dog runs', 'auto'), 'base');
stepReadRate(-1); // 1.0 -> 0.9
assert.equal(reader.rate, 0.9);
speaking = false;
speak('the dog runs', 'auto');
const baseUtt = spoken[spoken.length - 1];
assert.equal(baseUtt.voice.voiceURI, 'en-us-natural');
assert.ok(Math.abs(baseUtt.rate - 0.9) < 0.01);
baseUtt.onend();

// 6. CJK sentenceRuns: zero ASCII spaces, punctuation merged/skipped, ruby <rt> stripped
setLanguagePair({
  id: 'en-ja',
  label: 'English → Japanese',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
  target: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false, tts_locales: ['ja-JP'] },
});
const jaSent = new FakeEl('span', ['sent'], '', [
  new FakeEl('button', ['sent-play'], '▸'),
  new FakeEl('span', ['es'], '', [
    new FakeEl('ruby', [], '', [
      new FakeEl('span', [], '東京'),
      new FakeEl('rt', ['reading-aid'], 'とうきょう'),
    ]),
  ]),
  new FakeEl('span', ['es'], 'に行く'),
  new FakeEl('span', ['es'], '。'),
]);
const jaRuns = sentenceRuns(jaSent);
assert.equal(jaRuns.length, 1);
assert.equal(jaRuns[0].text, '東京に行く。');
assert.equal(jaRuns[0].text.includes(' '), false);

// Punctuation-only sentence produces zero runs
const punctSent = new FakeEl('span', ['sent'], '', [
  new FakeEl('span', ['en'], '...'),
]);
assert.equal(sentenceRuns(punctSent).length, 0);

// 7. Long text chunking
const longText = 'Uno, dos, tres, cuatro, cinco. '.repeat(12);
const chunks = chunkTextForSpeech(longText, { role: 'base', maxChars: 90 });
assert.ok(chunks.length >= 4);
assert.ok(chunks.every((c) => c.text.length <= 90));

// 8. Mid-sentence runIndex resume, onboundary word highlight, and error pausing + toast
setLanguagePair({
  id: 'en-es',
  label: 'English → Spanish',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
  target: { code: 'es', name: 'Spanish', script: 'latin', word_spaced: true, tts_locales: ['es-ES', 'es-MX'] },
});
refreshVoices();
const w1 = new FakeEl('span', ['w'], 'gato');
const w2 = new FakeEl('span', ['w'], 'negro');
const esSpan = new FakeEl('span', ['es'], '', [w1, new FakeEl('span', [], ' '), w2]);
const enSpan = new FakeEl('span', ['en'], 'sleeps');
const biSent = new FakeEl('span', ['sent'], '', [esSpan, enSpan]);
proseSentences.push(biSent);

speaking = false;
const readPromise = readAloud(biSent);
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.state, 'playing');
assert.equal(reader.runIndex, 0);
assert.equal(esSpan.classList.contains('speaking-run'), true);

// Fire onboundary on second word ('negro' starts at index 5)
const u1 = spoken[spoken.length - 1];
u1.onboundary({ name: 'word', charIndex: 5 });
assert.equal(w2.classList.contains('speaking-word'), true);

// Advance to second run
u1.onend();
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.runIndex, 1);
assert.equal(enSpan.classList.contains('speaking-run'), true);

// Pause and resume must resume at runIndex 1 (not 0)
pauseReading();
assert.equal(reader.state, 'paused');
assert.equal(reader.runIndex, 1);
assert.equal(enSpan.classList.contains('speaking-run'), false);

const resumePromise = resumeReading();
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.runIndex, 1);
const u2 = spoken[spoken.length - 1];
assert.equal(u2.text, 'sleeps');

// Real synthesis error pauses on current sentence and shows error toast
const toastsBefore = toasts.length;
u2.onerror({ error: 'synthesis-failed' });
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.state, 'paused');
assert.equal(reader.index, 0);
assert.equal(reader.node, biSent);
assert.ok(toasts.slice(toastsBefore).some((t) => t.kind.includes('err')));

// 9. beforeunload cancels active speech
const cancelsBefore = cancelCount;
for (const fn of winListeners.get('beforeunload') || []) fn();
assert.ok(cancelCount > cancelsBefore);
assert.equal(reader.state, 'idle');

await readPromise;
await resumePromise;
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout
