/**
 * Dedicated Web Worker for zero-setup in-browser Kokoro ONNX neural TTS.
 *
 * Lazy-loads `kokoro-js` only on explicit `load` or `synthesize` messages so
 * page startup incurs zero network or memory overhead. Runs ONNX inference off
 * the main thread with automatic WebGPU -> WASM fallback and transfers WAV
 * buffers zero-copy back to the main thread.
 */

import { installGlobalErrorHandlers } from './diag.js';

const DEFAULT_MODEL_ID = 'onnx-community/Kokoro-82M-v1.0-ONNX';
const KOKORO_VENDOR_DIR_URL = new URL('../../vendor/kokoro/', import.meta.url).href;
const KOKORO_MODULE_URL = new URL('../../vendor/kokoro/index.js', import.meta.url).href;

installGlobalErrorHandlers('kokoro-worker', self);

let ttsInstance = null;
let loadedModelId = '';
let activeDevice = 'wasm';
let loadPromise = null;
let loadGeneration = 0;
let runtimeLoaderOverride = null;

/**
 * Test-only dependency injection hook so unit tests can mock the Kokoro
 * runtime without passing untrusted module URLs over postMessage.
 */
export function setKokoroRuntimeLoaderForTests(loader) {
  runtimeLoaderOverride = typeof loader === 'function' ? loader : null;
}

function assertNoCustomModuleUrl(msg) {
  if (msg && msg.moduleUrl !== undefined && msg.moduleUrl !== null && String(msg.moduleUrl).trim() !== '') {
    throw new Error('Custom moduleUrl overrides are not permitted.');
  }
}

function encodePcmToWav(float32Samples, sampleRate) {
  const numSamples = float32Samples.length;
  const bytesPerSample = 2;
  const dataSize = numSamples * bytesPerSample;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i += 1) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * bytesPerSample, true);
  view.setUint16(32, bytesPerSample, true);
  view.setUint16(34, 16, true); // Bits per sample
  writeStr(36, 'data');
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i += 1) {
    const clamped = Math.max(-1, Math.min(1, float32Samples[i] || 0));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}

async function detectDevice() {
  try {
    if (typeof navigator !== 'undefined' && navigator.gpu && typeof navigator.gpu.requestAdapter === 'function') {
      const adapter = await navigator.gpu.requestAdapter();
      if (adapter) return 'webgpu';
    }
  } catch {
    // WebGPU unavailable; fall back to WASM
  }
  return 'wasm';
}

function ensureModelLoaded(modelId) {
  const targetModel = String(modelId || DEFAULT_MODEL_ID).trim() || DEFAULT_MODEL_ID;
  if (ttsInstance && loadedModelId === targetModel) {
    return Promise.resolve(ttsInstance);
  }
  if (loadPromise && loadedModelId === targetModel) {
    return loadPromise;
  }

  const gen = ++loadGeneration;
  loadedModelId = targetModel;

  loadPromise = (async () => {
    const preferredDevice = await detectDevice();
    if (gen !== loadGeneration) {
      throw new Error('Model download canceled.');
    }
    activeDevice = preferredDevice;

    self.postMessage({
      type: 'progress',
      status: 'loading',
      file: '',
      progress: 0,
      loaded: 0,
      total: 0,
      device: preferredDevice,
    });

    const mod = runtimeLoaderOverride
      ? await runtimeLoaderOverride()
      : await import(/* @vite-ignore */ KOKORO_MODULE_URL);
    if (gen !== loadGeneration) {
      throw new Error('Model download canceled.');
    }
    if (mod?.env && typeof mod.env === 'object') {
      mod.env.wasmPaths = KOKORO_VENDOR_DIR_URL;
    }
    const KokoroTTS = mod?.KokoroTTS || mod?.default?.KokoroTTS || mod?.default;
    if (!KokoroTTS || typeof KokoroTTS.from_pretrained !== 'function') {
      throw new Error('Failed to initialize Kokoro ONNX runtime module.');
    }

    const loadWithDevice = async (device) => {
      activeDevice = device;
      const dtype = device === 'webgpu' ? 'fp32' : 'q8';
      return KokoroTTS.from_pretrained(targetModel, {
        dtype,
        device,
        progress_callback: (info) => {
          if (gen !== loadGeneration) return;
          const rawProgress = Number(info?.progress);
          const loaded = Number(info?.loaded) || 0;
          const total = Number(info?.total) || 0;
          const pct = Number.isFinite(rawProgress)
            ? Math.max(0, Math.min(100, rawProgress))
            : (total > 0 ? Math.max(0, Math.min(100, (loaded / total) * 100)) : 0);
          self.postMessage({
            type: 'progress',
            status: String(info?.status || 'downloading'),
            file: String(info?.file || ''),
            progress: pct,
            loaded,
            total,
            device,
          });
        },
      });
    };

    let instance;
    try {
      instance = await loadWithDevice(preferredDevice);
    } catch (webgpuErr) {
      if (preferredDevice !== 'webgpu' || gen !== loadGeneration) {
        throw webgpuErr;
      }
      self.postMessage({
        type: 'progress',
        status: 'fallback',
        file: '',
        progress: 0,
        loaded: 0,
        total: 0,
        device: 'wasm',
      });
      instance = await loadWithDevice('wasm');
    }

    if (gen !== loadGeneration) {
      throw new Error('Model download canceled.');
    }
    ttsInstance = instance;
    self.postMessage({
      type: 'ready',
      model: targetModel,
      device: activeDevice,
    });
    return instance;
  })().catch((err) => {
    if (gen === loadGeneration) {
      ttsInstance = null;
      loadedModelId = '';
      loadPromise = null;
    }
    throw err;
  });

  return loadPromise;
}

self.addEventListener('message', async (event) => {
  const msg = event?.data || {};
  const { type, id } = msg;

  if (type === 'cancel') {
    loadGeneration += 1;
    loadPromise = null;
    if (!ttsInstance) loadedModelId = '';
    self.postMessage({ type: 'canceled', id });
    return;
  }

  if (type === 'load') {
    try {
      assertNoCustomModuleUrl(msg);
      await ensureModelLoaded(msg.model);
      self.postMessage({
        type: 'loaded',
        id,
        model: loadedModelId,
        device: activeDevice,
      });
    } catch (err) {
      self.postMessage({
        type: 'error',
        id,
        error: err?.message || 'Failed to load Kokoro ONNX model.',
      });
    }
    return;
  }

  if (type === 'synthesize') {
    try {
      assertNoCustomModuleUrl(msg);
      const instance = await ensureModelLoaded(msg.model);
      const voice = String(msg.voice || 'af_heart').trim() || 'af_heart';
      const text = String(msg.text || '').trim();
      if (!text) {
        throw new Error('Text to synthesize must not be empty.');
      }
      const generated = await instance.generate(text, { voice });
      const samples = generated?.audio instanceof Float32Array
        ? generated.audio
        : new Float32Array(generated?.audio || []);
      const sampleRate = Number(generated?.sampling_rate) || 24000;
      const wavBuffer = encodePcmToWav(samples, sampleRate);
      const duration = sampleRate > 0 ? samples.length / sampleRate : 0;
      self.postMessage(
        {
          type: 'audio',
          id,
          wavBuffer,
          sampleRate,
          duration,
        },
        [wavBuffer],
      );
    } catch (err) {
      self.postMessage({
        type: 'error',
        id,
        error: err?.message || 'Browser neural synthesis failed.',
      });
    }
  }
});
