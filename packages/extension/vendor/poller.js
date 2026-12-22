/**
 * Reusable asynchronous polling controller with in-flight guards and timer cleanup.
 * Shared across the web UI fallback poller and the browser extension popup.
 */

export function createPoller(
  task,
  {
    intervalMs = 4000,
    immediate = false,
    onError = null,
    setTimeoutImpl = setTimeout,
    clearTimeoutImpl = clearTimeout,
  } = {},
) {
  let active = false;
  let inFlight = false;
  let timer = null;

  function clearPendingTimer() {
    if (timer !== null) {
      clearTimeoutImpl(timer);
      timer = null;
    }
  }

  function scheduleNext() {
    if (!active || timer !== null) return;
    timer = setTimeoutImpl(() => {
      timer = null;
      runTick();
    }, intervalMs);
  }

  async function runTick() {
    if (!active) return;
    if (inFlight) {
      scheduleNext();
      return;
    }
    inFlight = true;
    try {
      await task();
    } catch (err) {
      if (typeof onError === 'function') {
        onError(err);
      }
    } finally {
      inFlight = false;
      if (active) {
        scheduleNext();
      }
    }
  }

  function start() {
    if (active) return;
    active = true;
    if (immediate) {
      runTick();
    } else {
      scheduleNext();
    }
  }

  function stop() {
    active = false;
    clearPendingTimer();
  }

  return {
    start,
    stop,
    isActive: () => active,
    isInFlight: () => inFlight,
  };
}
