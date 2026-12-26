/**
 * Focus-preserving busy/disabled action helpers (WCAG 2.2 SC 2.4.3, 2.1.1, 4.1.2).
 *
 * Uses `aria-disabled="true"` and `aria-busy="true"` instead of native `.disabled = true`
 * so keyboard focus never drops to `document.body` during async requests or terminal
 * disabled states (especially inside `inert`-backed overlays).
 *
 * Synced to packages/extension/vendor/busy-action.js via tools/sync_extension_assets.py.
 */

const inFlightButtons = new WeakSet();

export function isAriaDisabled(el) {
  if (!el) return false;
  if (el.disabled) return true;
  if (typeof el.getAttribute === 'function' && el.getAttribute('aria-disabled') === 'true') {
    return true;
  }
  return inFlightButtons.has(el);
}

export function setAriaDisabled(el, disabled, { busy } = {}) {
  if (!el) return;
  const next = Boolean(disabled);
  if (next) {
    if ('disabled' in el && el.disabled) {
      el.disabled = false;
    }
    if (typeof el.setAttribute === 'function') {
      el.setAttribute('aria-disabled', 'true');
    }
  } else if (typeof el.removeAttribute === 'function') {
    el.removeAttribute('aria-disabled');
  }

  if (typeof busy === 'boolean') {
    if (busy) {
      if (typeof el.setAttribute === 'function') {
        el.setAttribute('aria-busy', 'true');
      }
    } else if (typeof el.removeAttribute === 'function') {
      el.removeAttribute('aria-busy');
    }
  }
}

export async function runFocusPreservingAction(
  button,
  fn,
  {
    busyText = null,
    busyHtml = null,
    restoreLabel = null,
    keepDisabled = false,
  } = {},
) {
  if (typeof fn !== 'function') return undefined;
  if (!button) return fn(null);
  if (isAriaDisabled(button)) return undefined;

  inFlightButtons.add(button);
  const originalLabel = restoreLabel !== null ? restoreLabel : button.textContent;
  const mutatedLabel = busyHtml !== null || busyText !== null;

  setAriaDisabled(button, true, { busy: true });
  if (busyHtml !== null) {
    button.innerHTML = busyHtml;
  } else if (busyText !== null) {
    button.textContent = busyText;
  }

  let succeeded = false;
  let result;
  try {
    result = await fn(button);
    succeeded = true;
    return result;
  } finally {
    inFlightButtons.delete(button);
    const shouldKeepDisabled = succeeded
      && (typeof keepDisabled === 'function' ? Boolean(keepDisabled(result)) : Boolean(keepDisabled));
    if (shouldKeepDisabled) {
      setAriaDisabled(button, true, { busy: false });
    } else {
      setAriaDisabled(button, false, { busy: false });
      if (mutatedLabel && originalLabel !== undefined) {
        button.textContent = originalLabel;
      }
    }
  }
}
