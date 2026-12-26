import { describe, it, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { parseSseFrame, streamSse } from '../../packages/ui/static/js/lib/sse.js';

const origFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = origFetch;
});

function makeSseStream(chunks) {
  const enc = new TextEncoder();
  let idx = 0;
  return {
    ok: true,
    status: 200,
    headers: { get: (k) => (k.toLowerCase() === 'content-type' ? 'text/event-stream' : '') },
    body: {
      getReader() {
        return {
          async read() {
            if (idx < chunks.length) {
              return { value: enc.encode(chunks[idx++]), done: false };
            }
            return { value: undefined, done: true };
          },
          releaseLock() {},
        };
      },
    },
  };
}

describe('lib/sse.js (zero-DOM SSE client)', () => {
  it('parses event names, multi-line data, comments, and JSON payloads', () => {
    assert.equal(parseSseFrame(': keep-alive\n'), null);
    assert.deepEqual(
      parseSseFrame('event: delta\ndata: {"text":"hola"}'),
      { event: 'delta', payload: { text: 'hola' } },
    );
    assert.deepEqual(
      parseSseFrame('data: plain line 1\ndata: plain line 2'),
      { event: 'message', payload: { text: 'plain line 1\nplain line 2' } },
    );
  });

  it('streams delta frames and resolves with done payload', async () => {
    const deltas = [];
    let doneData = null;
    globalThis.fetch = async () => makeSseStream([
      'event: delta\ndata: {"text":"Ho"}\n\n',
      'event: delta\ndata: {"delta":"la"}\n\nevent: done\ndata: {"explanation":"Hola"}\n\n',
    ]);

    const result = await streamSse('/api/explain/stream', { text: 'hola' }, {
      onDelta: (chunk) => deltas.push(chunk),
      onDone: (payload) => { doneData = payload; },
    });

    assert.deepEqual(deltas, ['Ho', 'la']);
    assert.deepEqual(doneData, { explanation: 'Hola' });
    assert.deepEqual(result, { explanation: 'Hola' });
  });

  it('falls back cleanly on non-SSE JSON responses', async () => {
    const deltas = [];
    let doneData = null;
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      async text() { return JSON.stringify({ translation: 'hello' }); },
    });

    const result = await streamSse('/api/translate/stream', { text: 'hola' }, {
      onDelta: (chunk) => deltas.push(chunk),
      onDone: (payload) => { doneData = payload; },
    });

    assert.deepEqual(deltas, ['hello']);
    assert.deepEqual(doneData, { translation: 'hello' });
    assert.deepEqual(result, { translation: 'hello' });
  });

  it('throws and invokes onError on HTTP and SSE error events', async () => {
    let seenErr = null;
    globalThis.fetch = async () => ({
      ok: false,
      status: 503,
      async text() { return JSON.stringify({ detail: 'Model offline' }); },
    });
    await assert.rejects(
      () => streamSse('/api/explain/stream', {}, { onError: (e) => { seenErr = e; } }),
      /Model offline/,
    );
    assert.match(seenErr.message, /Model offline/);

    let streamErr = null;
    globalThis.fetch = async () => makeSseStream([
      'event: error\ndata: {"error":"Stream aborted"}\n\n',
    ]);
    await assert.rejects(
      () => streamSse('/api/explain/stream', {}, { onError: (e) => { streamErr = e; } }),
      /Stream aborted/,
    );
    assert.match(streamErr.message, /Stream aborted/);
  });

  it('formats FastAPI 422 validation error arrays consistently with api.js', async () => {
    let seenErr = null;
    globalThis.fetch = async () => ({
      ok: false,
      status: 422,
      async text() {
        return JSON.stringify({
          detail: [{ loc: ['body', 'text'], msg: 'Field required' }],
          request_id: 'req-422',
        });
      },
    });
    await assert.rejects(
      () => streamSse('/api/explain/stream', {}, { onError: (e) => { seenErr = e; } }),
      /text: Field required/,
    );
    assert.equal(seenErr.status, 422);
    assert.equal(seenErr.requestId, 'req-422');
  });
});
