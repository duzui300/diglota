import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  MAX_ENGLISH_CHARS,
  MAX_KOKORO_TOKENS,
  buildTokenSafePhonemeChunks,
  sanitizeKokoroPhonemes,
  splitLongStringByWords,
  splitPhonemeSegmentForTokenizer,
  tokenLengthOf,
} from '../../packages/ui/static/js/lib/kokoro-chunking.js';
import {
  CHUNK_SILENCE_MS,
  encodePcmToWav,
  stitchAudioChunks,
  toFloat32Samples,
} from '../../packages/ui/static/js/lib/kokoro-audio.js';
import {
  createKokoroWorkerController,
  formatWorkerError,
} from '../../packages/ui/static/js/lib/kokoro-worker-controller.js';
import { DEFAULT_BROWSER_NEURAL_MODEL } from '../../packages/ui/static/js/lib/kokoro-catalog.js';

function createCharTokenizer() {
  return (text) => ({
    input_ids: {
      dims: [1, String(text).length],
      text,
    },
  });
}

describe('kokoro-chunking.js pure phoneme sanitization and chunking', () => {
  it('sanitizes hyphens, Devanagari danda, disallowed symbols, and repeated whitespace', () => {
    assert.equal(sanitizeKokoroPhonemes('hə-loʊ।   [123]  wɜːld!'), 'hə loʊ. wɜːld!');
    assert.equal(sanitizeKokoroPhonemes(null), '');
  });

  it('extracts token lengths from dims, size, length, data.length, and nullish inputs', () => {
    assert.equal(tokenLengthOf(null), 0);
    assert.equal(tokenLengthOf({ dims: [1, 42] }), 42);
    assert.equal(tokenLengthOf({ size: 17 }), 17);
    assert.equal(tokenLengthOf({ length: 9 }), 9);
    assert.equal(tokenLengthOf({ data: new Int32Array(12) }), 12);
    assert.equal(tokenLengthOf({}), 0);
  });

  it('splits long strings by clauses, words, and hard character bounds', () => {
    assert.deepEqual(splitLongStringByWords('   ', 20), []);
    assert.deepEqual(splitLongStringByWords('Short line.', 50), ['Short line.']);

    const clauses = 'First clause here. Second clause here. Third clause here.';
    const splitClauses = splitLongStringByWords(clauses, 25);
    assert.deepEqual(splitClauses, [
      'First clause here.',
      'Second clause here.',
      'Third clause here.',
    ]);

    const longClause = 'alpha beta gamma delta epsilon zeta';
    const wordSplits = splitLongStringByWords(longClause, 14);
    assert.ok(wordSplits.every((part) => part.length <= 14));
    assert.equal(wordSplits.join(' '), longClause);

    const unbroken = 'abcdefghijklmnopqrstuvwxyz';
    assert.deepEqual(splitLongStringByWords(unbroken, 10), ['abcdefghij', 'klmnopqrst', 'uvwxyz']);
    assert.equal(MAX_ENGLISH_CHARS, 250);
    assert.equal(MAX_KOKORO_TOKENS, 450);
  });

  it('splits oversized phoneme segments recursively by word and character midpoint', () => {
    const tokenizer = createCharTokenizer();
    const parts = splitPhonemeSegmentForTokenizer('uno dos tres cuatro', tokenizer, 10);
    assert.ok(parts.length >= 2);
    assert.ok(parts.every((p) => p.text.length <= 10));

    const singleWord = splitPhonemeSegmentForTokenizer('abcdefghij', tokenizer, 4);
    assert.ok(singleWord.length >= 3);
    assert.ok(singleWord.every((p) => p.text.length <= 4));

    const tiny = splitPhonemeSegmentForTokenizer('ab', tokenizer, 1);
    assert.equal(tiny.length, 1);
    assert.equal(tiny[0].text, 'ab');

    assert.throws(
      () => splitPhonemeSegmentForTokenizer('hola', () => ({}), 10),
      /Failed to tokenize Kokoro phonemes/,
    );
  });

  it('packs clauses into token-safe chunks and splits oversized individual clauses', () => {
    const tokenizer = createCharTokenizer();
    const single = buildTokenSafePhonemeChunks(['hola', 'mundo'], tokenizer, 30);
    assert.equal(single.length, 1);
    assert.equal(single[0].text, 'hola mundo');

    const packed = buildTokenSafePhonemeChunks(
      ['uno dos', 'tres cuatro', 'cinco seis siete ocho'],
      tokenizer,
      12,
    );
    assert.ok(packed.length >= 3);
    assert.ok(packed.every((chunk) => chunk.text.length <= 12));

    assert.throws(
      () => buildTokenSafePhonemeChunks(['hola'], () => ({}), 10),
      /Failed to tokenize Kokoro phonemes/,
    );
  });
});

describe('kokoro-audio.js pure PCM stitching and WAV encoding', () => {
  it('converts arrays to Float32Array and stitches chunks with 90ms silence padding', () => {
    assert.equal(CHUNK_SILENCE_MS, 90);
    const existing = new Float32Array([0.25, -0.25]);
    assert.equal(toFloat32Samples({ audio: existing }), existing);
    assert.deepEqual([...toFloat32Samples({ audio: [0.5, -0.5] })], [0.5, -0.5]);
    assert.deepEqual([...toFloat32Samples(null)], []);

    const onlyOne = { audio: new Float32Array([0.1, 0.2]), sampling_rate: 24000 };
    assert.equal(stitchAudioChunks([onlyOne]), onlyOne);

    const stitched = stitchAudioChunks([
      { audio: new Float32Array([0.5, 0.5]), sampling_rate: 1000 },
      { audio: new Float32Array([-0.5, -0.5]), sampling_rate: 1000 },
    ]);
    // 90ms at 1000 Hz = 90 silence samples between 2 + 2 samples
    assert.equal(stitched.sampling_rate, 1000);
    assert.equal(stitched.audio.length, 94);
    assert.equal(stitched.audio[0], 0.5);
    assert.equal(stitched.audio[1], 0.5);
    assert.equal(stitched.audio[2], 0);
    assert.equal(stitched.audio[91], 0);
    assert.equal(stitched.audio[92], -0.5);
    assert.equal(stitched.audio[93], -0.5);
  });

  it('encodes Float32 PCM samples into a valid mono 16-bit RIFF WAV buffer with clamping', () => {
    const samples = new Float32Array([-2, -1, 0, 0.5, 1, 2]);
    const wav = encodePcmToWav(samples, 24000);
    assert.equal(wav.byteLength, 44 + samples.length * 2);

    const view = new DataView(wav);
    const ascii = (offset, len) => String.fromCharCode(...new Uint8Array(wav, offset, len));
    assert.equal(ascii(0, 4), 'RIFF');
    assert.equal(view.getUint32(4, true), 36 + samples.length * 2);
    assert.equal(ascii(8, 4), 'WAVE');
    assert.equal(ascii(12, 4), 'fmt ');
    assert.equal(view.getUint16(20, true), 1); // PCM
    assert.equal(view.getUint16(22, true), 1); // Mono
    assert.equal(view.getUint32(24, true), 24000);
    assert.equal(view.getUint16(34, true), 16); // 16-bit
    assert.equal(ascii(36, 4), 'data');
    assert.equal(view.getUint32(40, true), samples.length * 2);

    assert.equal(view.getInt16(44, true), -32768);
    assert.equal(view.getInt16(46, true), -32768);
    assert.equal(view.getInt16(48, true), 0);
    assert.equal(view.getInt16(52, true), 32767);
    assert.equal(view.getInt16(54, true), 32767);
  });
});

describe('kokoro-worker-controller.js side-effect-free controller factory', () => {
  it('formats worker errors with fallback messages and 800-char stack truncation', () => {
    const longStack = `Error: boom\n${'x'.repeat(1000)}`;
    const formatted = formatWorkerError({ name: 'RangeError', message: 'OOM', stack: longStack }, 'Fallback');
    assert.equal(formatted.name, 'RangeError');
    assert.equal(formatted.error, 'OOM');
    assert.equal(formatted.stack.length, 800);
    assert.equal(formatted.stack.endsWith('…'), true);

    const fallback = formatWorkerError({}, 'Default failure');
    assert.deepEqual(fallback, { name: 'Error', error: 'Default failure' });
  });

  it('loads model, coalesces concurrent loads, preloads eSpeak, and synthesizes without touching global self', async () => {
    const hadSelf = Object.prototype.hasOwnProperty.call(globalThis, 'self');
    const posted = [];
    const transfers = [];
    const generateCalls = [];
    const espeakVoices = [];
    let fromPretrainedCalls = 0;

    const controller = createKokoroWorkerController({
      postMessage(msg, transfer) {
        posted.push(msg);
        transfers.push(transfer || null);
      },
      yieldToEventLoop: async () => {},
      runtimeLoader: async () => ({
        env: { wasmPaths: '' },
        KokoroTTS: {
          async from_pretrained(modelId, opts) {
            fromPretrainedCalls += 1;
            opts.progress_callback({ status: 'downloading', file: 'model.onnx', loaded: 50, total: 100 });
            return {
              tokenizer: createCharTokenizer(),
              async generate(text, genOpts) {
                generateCalls.push({ kind: 'en', text, voice: genOpts.voice });
                return { audio: new Float32Array([0.2, -0.2]), sampling_rate: 24000 };
              },
              async generate_from_ids(ids, genOpts) {
                generateCalls.push({ kind: 'ids', text: ids.text, voice: genOpts.voice });
                return { audio: new Float32Array([0.3, -0.3]), sampling_rate: 24000 };
              },
            };
          },
        },
      }),
      phonemizerLoader: async () => ({
        async initialize() {},
        async setVoice(v) { espeakVoices.push(v); },
        getPhonemes(text) {
          return [{ phonemes: `ph ${text}`, terminator: '.', isSentenceEnd: true }];
        },
      }),
    });

    await Promise.all([
      controller.handleMessage({ type: 'load', id: 1, preloadEspeak: true }),
      controller.handleMessage({ type: 'load', id: 2 }),
    ]);

    assert.equal(fromPretrainedCalls, 1);
    assert.ok(posted.some((m) => m.type === 'progress' && m.progress === 50));
    assert.ok(posted.some((m) => m.type === 'ready' && m.model === DEFAULT_BROWSER_NEURAL_MODEL));
    assert.equal(posted.filter((m) => m.type === 'loaded').length, 2);

    // English multi-chunk synthesis
    const longEnglish = Array.from({ length: 40 }, (_, i) => `Sentence number ${i} here.`).join(' ');
    await controller.handleMessage({ type: 'synthesize', id: 3, text: longEnglish, voice: 'af_heart', lang: 'en' });
    const enAudioIdx = posted.findIndex((m) => m.type === 'audio' && m.id === 3);
    assert.ok(enAudioIdx >= 0);
    assert.equal(transfers[enAudioIdx]?.[0], posted[enAudioIdx].wavBuffer);
    assert.ok(generateCalls.filter((c) => c.kind === 'en').length > 1);

    // Non-English eSpeak synthesis & cached voice reuse
    await controller.handleMessage({ type: 'synthesize', id: 4, text: 'Hola', voice: 'ef_dora', lang: 'es-MX' });
    await controller.handleMessage({ type: 'synthesize', id: 5, text: 'Adios', voice: 'ef_dora', lang: 'es' });
    assert.deepEqual(espeakVoices, ['es']);
    assert.equal(posted.filter((m) => m.type === 'audio' && (m.id === 4 || m.id === 5)).length, 2);

    // Verify globalThis.self was not created or mutated
    assert.equal(Object.prototype.hasOwnProperty.call(globalThis, 'self'), hadSelf);
  });

  it('rejects custom moduleUrl overrides, empty text, unsupported languages, and handles synthesis cancellation', async () => {
    const posted = [];
    let chunkCount = 0;

    const controller = createKokoroWorkerController({
      postMessage(msg) {
        posted.push(msg);
      },
      yieldToEventLoop: async () => {
        if (chunkCount === 1) {
          await controller.handleMessage({ type: 'cancel_synthesize', id: 23 });
        }
      },
      runtimeLoader: async () => ({
        KokoroTTS: {
          async from_pretrained() {
            return {
              async generate() {
                chunkCount += 1;
                return { audio: new Float32Array([0.1, -0.1]), sampling_rate: 24000 };
              },
            };
          },
        },
      }),
    });

    await controller.handleMessage({ type: 'load', id: 20, moduleUrl: 'https://evil.example/kokoro.js' });
    const urlErr = posted.find((m) => m.type === 'error' && m.id === 20);
    assert.match(urlErr?.error || '', /moduleUrl overrides are not permitted/);

    await controller.handleMessage({ type: 'synthesize', id: 21, text: '   ', voice: 'af_heart' });
    const emptyErr = posted.find((m) => m.type === 'error' && m.id === 21);
    assert.match(emptyErr?.error || '', /must not be empty/);

    await controller.handleMessage({ type: 'synthesize', id: 22, text: 'Hallo', voice: '', lang: 'de' });
    const langErr = posted.find((m) => m.type === 'error' && m.id === 22);
    assert.match(langErr?.error || '', /does not support "de" offline/);

    const longEnglish = Array.from({ length: 30 }, (_, i) => `Long segment ${i} text.`).join(' ');
    await controller.handleMessage({ type: 'synthesize', id: 23, text: longEnglish, voice: 'af_heart', lang: 'en' });
    assert.ok(posted.some((m) => m.type === 'canceled' && m.id === 23));
    assert.equal(chunkCount, 1);

    await controller.handleMessage({ type: 'cancel', id: 24 });
    assert.ok(posted.some((m) => m.type === 'canceled' && m.id === 24));
  });
});
