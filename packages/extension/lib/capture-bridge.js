/**
 * Shared bridge for invoking packages/extension/capture.js entry points
 * ('probe', 'readSelection', 'capture') via chrome.scripting.executeScript.
 */

export const CAPTURE_SCRIPT_FILE = 'capture.js';

export const CAPTURE_MODES = Object.freeze({
  PROBE: 'probe',
  READ_SELECTION: 'readSelection',
  CAPTURE: 'capture',
});

/**
 * Self-contained page-context helper injected via chrome.scripting.executeScript.
 * Must NOT reference outer imports or closures.
 */
export function invokeOrStageCaptureMode(mode) {
  const scope = typeof globalThis !== 'undefined'
    ? globalThis
    : (typeof window !== 'undefined' ? window : null);
  const doc = typeof document !== 'undefined' ? document : null;
  const win = typeof window !== 'undefined' ? window : null;
  const api = scope && scope.__diglotaCapture ? scope.__diglotaCapture : null;
  if (api) {
    if (mode === 'probe' && typeof api.probeCurrentPage === 'function') {
      return { __diglotaBridge: true, loaded: true, value: api.probeCurrentPage(doc, win) };
    }
    if (mode === 'readSelection' && typeof api.readSelectionText === 'function') {
      return { __diglotaBridge: true, loaded: true, value: api.readSelectionText(doc, win) };
    }
    if (mode === 'capture' && typeof api.captureCurrentPage === 'function') {
      return { __diglotaBridge: true, loaded: true, value: api.captureCurrentPage(doc, win) };
    }
  }
  if (scope) {
    scope.__diglotaCaptureMode = mode;
  }
  return { __diglotaBridge: true, loaded: false };
}

export async function runCaptureBridge(chromeApi, target, mode = CAPTURE_MODES.CAPTURE) {
  const firstPass = await chromeApi.scripting.executeScript({
    target,
    func: invokeOrStageCaptureMode,
    args: [mode],
  });
  const staged = firstPass && firstPass[0] ? firstPass[0].result : null;
  if (staged && typeof staged === 'object' && staged.__diglotaBridge === true) {
    if (staged.loaded) {
      return staged.value;
    }
    const injected = await chromeApi.scripting.executeScript({
      target,
      files: [CAPTURE_SCRIPT_FILE],
    });
    return injected && injected[0] ? injected[0].result : null;
  }
  return staged;
}
