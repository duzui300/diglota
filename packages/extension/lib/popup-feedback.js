/**
 * Single feedback presenter for the Diglota browser extension popup.
 * Owns #submit-error, #jobs-error, #status-pill, #llm-warning,
 * #btn-submit busy/enabled state, and deduplicated live-region announcements.
 */

import { $, announce, clearFieldError, setFieldError } from '../vendor/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../vendor/busy-action.js';
import { DEFAULT_SUBMIT_LABEL } from './contracts.js';

export function createPopupFeedback({
  doc = null,
  store = null,
  announceImpl = announce,
  announceOnceOverride = null,
} = {}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const fallbackAnnouncements = new Map();

  function getLastAnnouncement(key) {
    if (store && typeof store.getLastAnnouncement === 'function') {
      return store.getLastAnnouncement(key);
    }
    return fallbackAnnouncements.get(key);
  }

  function setLastAnnouncement(key, text) {
    if (store && typeof store.setLastAnnouncement === 'function') {
      store.setLastAnnouncement(key, text);
    } else {
      fallbackAnnouncements.set(key, text);
    }
  }

  function clearAnnouncement(key) {
    if (store && typeof store.clearAnnouncement === 'function') {
      store.clearAnnouncement(key);
    } else {
      fallbackAnnouncements.delete(key);
    }
  }

  function announceOnce(key, message, { politeness = 'polite' } = {}) {
    const text = String(message ?? '').trim();
    if (!text) {
      clearAnnouncement(key);
      return;
    }
    if (typeof announceOnceOverride === 'function') {
      announceOnceOverride(key, text, { politeness });
      return;
    }
    if (getLastAnnouncement(key) === text) return;
    setLastAnnouncement(key, text);
    announceImpl(text, { politeness });
  }

  function announceNow(message, { politeness = 'polite' } = {}) {
    const text = String(message ?? '').trim();
    if (!text) return;
    announceImpl(text, { politeness });
  }

  function setStatusPill({ online, text, title, announcement = '', politeness = 'polite' }) {
    const pill = query('#status-pill');
    const label = query('#status-text');
    const sr = query('#status-sr');
    if (pill) {
      pill.classList.toggle('is-online', Boolean(online));
      pill.classList.toggle('is-offline', online === false);
      if (title) pill.title = title;
    }
    if (label) label.textContent = text;
    if (sr) {
      if (online === true) sr.textContent = title ? `${title}. ` : 'Connected. ';
      else if (online === false) sr.textContent = title ? `Disconnected. ${title}. ` : 'Disconnected. ';
      else sr.textContent = '';
    }
    if (announcement) {
      announceOnce('connection-status', announcement, { politeness });
    }
  }

  function setLlmWarningVisible(visible) {
    const warning = query('#llm-warning');
    if (!warning) return;
    warning.hidden = !visible;
    if (visible) {
      announceOnce(
        'llm-warning',
        'Connect an AI model to weave pages. Diglota is connected, but no weaving model is configured yet.',
        { politeness: 'assertive' },
      );
    } else {
      clearAnnouncement('llm-warning');
    }
  }

  function getSubmitErrorEl() {
    return query('#submit-error');
  }

  function getJobsErrorEl({ includeFallback = true } = {}) {
    const jobsErr = query('#jobs-error');
    if (jobsErr) return jobsErr;
    return includeFallback ? getSubmitErrorEl() : null;
  }

  function showSubmitError(message) {
    const errEl = getSubmitErrorEl();
    if (!errEl) return;
    errEl.textContent = message;
    errEl.hidden = false;
    announceNow(message, { politeness: 'assertive' });
  }

  function clearSubmitError({ fieldEl = null } = {}) {
    const errEl = getSubmitErrorEl();
    if (fieldEl) {
      clearFieldError(fieldEl, errEl);
      return;
    }
    if (errEl) {
      errEl.hidden = true;
    }
  }

  function showSubmitFieldError(fieldEl, message) {
    setFieldError(fieldEl, getSubmitErrorEl(), message);
  }

  function showJobsError(message, { includeFallback = true } = {}) {
    const errEl = getJobsErrorEl({ includeFallback });
    if (!errEl) return;
    errEl.textContent = message;
    errEl.hidden = false;
    announceNow(message, { politeness: 'assertive' });
  }

  function clearJobsError({ includeFallback = true } = {}) {
    const errEl = getJobsErrorEl({ includeFallback });
    if (errEl) {
      errEl.hidden = true;
    }
  }

  function showActionError(message) {
    const weaveSection = query('#weave-section');
    const jobsSection = query('#jobs-section');
    if (getSubmitErrorEl() && (!weaveSection || !weaveSection.hidden)) {
      showSubmitError(message);
      return;
    }
    if (getJobsErrorEl({ includeFallback: false }) && jobsSection && !jobsSection.hidden) {
      showJobsError(message, { includeFallback: false });
      return;
    }
    announceNow(message, { politeness: 'assertive' });
  }

  function getSubmitButton() {
    return query('#btn-submit');
  }

  function isSubmitBusy() {
    return isAriaDisabled(getSubmitButton());
  }

  function isSubmitFocused() {
    const btn = getSubmitButton();
    return Boolean(doc && btn && doc.activeElement === btn);
  }

  function setSubmitBusy() {
    const btn = getSubmitButton();
    if (!btn) return;
    setAriaDisabled(btn, true, { busy: true });
    btn.innerHTML = '<span class="spinner" aria-hidden="true"></span> Starting weave…';
  }

  function setSubmitQueued() {
    const btn = getSubmitButton();
    if (!btn) return;
    btn.textContent = 'Queued in Diglota';
    setAriaDisabled(btn, true, { busy: false });
  }

  function syncSubmitButton({ submitting, disabled, label = DEFAULT_SUBMIT_LABEL } = {}) {
    const btn = getSubmitButton();
    if (!btn) return;
    if (submitting) {
      setAriaDisabled(btn, true, { busy: true });
      return;
    }
    const isDisabled = Boolean(disabled);
    if ('disabled' in btn && btn.disabled) {
      btn.disabled = false;
    }
    setAriaDisabled(btn, isDisabled, { busy: false });
    if (!isDisabled) {
      btn.textContent = label;
    }
  }

  function resetSubmitAfterError({ label = DEFAULT_SUBMIT_LABEL } = {}) {
    const btn = getSubmitButton();
    if (!btn) return;
    setAriaDisabled(btn, false, { busy: false });
    btn.textContent = label;
  }

  function resetSubmitLabelIfIdle(submitting, label = DEFAULT_SUBMIT_LABEL) {
    const btn = getSubmitButton();
    if (btn && !submitting) {
      btn.textContent = label;
    }
  }

  function focusSubmitIfEnabled() {
    const btn = getSubmitButton();
    if (btn && !isAriaDisabled(btn) && typeof btn.focus === 'function') {
      btn.focus();
    }
  }

  return {
    __isPopupFeedback: true,
    announceOnce,
    clearAnnouncement,
    announceNow,
    setStatusPill,
    setLlmWarningVisible,
    showSubmitError,
    clearSubmitError,
    showSubmitFieldError,
    showJobsError,
    clearJobsError,
    showActionError,
    getSubmitButton,
    isSubmitBusy,
    isSubmitFocused,
    setSubmitBusy,
    setSubmitQueued,
    syncSubmitButton,
    resetSubmitAfterError,
    resetSubmitLabelIfIdle,
    focusSubmitIfEnabled,
  };
}

export function ensurePopupFeedback(feedback, { doc = null, store = null, announceOnce = null } = {}) {
  if (feedback && feedback.__isPopupFeedback) return feedback;
  return createPopupFeedback({
    doc,
    store,
    announceOnceOverride: typeof announceOnce === 'function' ? announceOnce : null,
  });
}
