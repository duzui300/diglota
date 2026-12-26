import { registerRouteCleanup } from './state.js';

export function isAbortError(err) {
  return Boolean(err && err.name === 'AbortError');
}

export function createRouteFetchGuard() {
  let controller = null;
  let generation = 0;
  let unregisterPreviousCleanup = null;

  function abortController(target) {
    if (!target) return;
    try {
      target.abort();
    } catch {
      // Ignore abort errors from stubbed controllers
    }
  }

  function abortCurrent() {
    if (controller) {
      const target = controller;
      controller = null;
      abortController(target);
    }
  }

  function cancel() {
    generation += 1;
    abortCurrent();
  }

  function begin({ registerCleanup = false, onCleanup = null } = {}) {
    abortCurrent();
    const currentController = typeof AbortController !== 'undefined' ? new AbortController() : null;
    controller = currentController;
    const gen = ++generation;

    const isCurrent = () => gen === generation;
    const signal = currentController ? currentController.signal : undefined;
    const release = () => {
      if (controller === currentController) controller = null;
    };

    let unregisterCleanup = () => {};
    if (registerCleanup) {
      if (typeof unregisterPreviousCleanup === 'function') {
        unregisterPreviousCleanup();
        unregisterPreviousCleanup = null;
      }
      unregisterCleanup = registerRouteCleanup(() => {
        if (controller === currentController) controller = null;
        abortController(currentController);
        if (gen === generation) generation += 1;
        if (unregisterPreviousCleanup === unregisterCleanup) {
          unregisterPreviousCleanup = null;
        }
        if (typeof onCleanup === 'function') onCleanup();
      });
      unregisterPreviousCleanup = unregisterCleanup;
    }

    return {
      gen,
      signal,
      isCurrent,
      release,
      unregisterCleanup,
    };
  }

  async function run(task, {
    busyEl = null,
    registerCleanup = false,
    onCleanup = null,
    onError = null,
  } = {}) {
    const req = begin({ registerCleanup, onCleanup });
    const setBusy = (value) => {
      if (busyEl && typeof busyEl.setAttribute === 'function') {
        busyEl.setAttribute('aria-busy', value);
      }
    };
    setBusy('true');

    try {
      const value = await task({ signal: req.signal, isCurrent: req.isCurrent });
      if (!req.isCurrent()) {
        return { aborted: true, stale: true, value: undefined, isCurrent: req.isCurrent };
      }
      return { aborted: false, stale: false, value, isCurrent: req.isCurrent };
    } catch (err) {
      if (isAbortError(err) || !req.isCurrent()) {
        return { aborted: true, stale: !req.isCurrent(), value: undefined, isCurrent: req.isCurrent };
      }
      setBusy('false');
      if (typeof onError === 'function') {
        onError(err);
        return { aborted: false, stale: false, error: err, value: undefined, isCurrent: req.isCurrent };
      }
      throw err;
    } finally {
      req.release();
      if (req.isCurrent()) {
        setBusy('false');
      }
    }
  }

  return {
    begin,
    cancel,
    run,
    get generation() { return generation; },
  };
}
