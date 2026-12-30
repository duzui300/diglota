/**
 * Dedicated Web Worker entry point for zero-setup in-browser Kokoro ONNX neural TTS.
 *
 * Delegates model lifecycle, phonemization, chunking, WAV encoding, and RPC
 * routing to `kokoro-worker-controller.js`.
 */

import { addDiagnosticsListener, installGlobalErrorHandlers } from './diag.js';
import { createKokoroWorkerController } from './kokoro-worker-controller.js';

addDiagnosticsListener((entry) => {
  try {
    if (typeof self !== 'undefined' && typeof self.postMessage === 'function') {
      self.postMessage({ type: 'diag', entry });
    }
  } catch {
    // Ignore postMessage failures when the worker is closing or unavailable.
  }
});

installGlobalErrorHandlers('kokoro-worker', self);

const controller = createKokoroWorkerController({
  postMessage: (msg, transfer) => (transfer ? self.postMessage(msg, transfer) : self.postMessage(msg)),
});

self.addEventListener('message', (event) => controller.handleMessage(event?.data || {}));

/**
 * Test-only dependency injection shims preserved for existing integration tests.
 * New unit tests should instantiate `createKokoroWorkerController` directly.
 */
export function setKokoroRuntimeLoaderForTests(loader) {
  controller.setRuntimeLoader(loader);
}

export function setKokoroPhonemizerLoaderForTests(loader) {
  controller.setPhonemizerLoader(loader);
}
