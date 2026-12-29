/**
 * Inspect request payload builders and two-phase tab capture helpers
 * for the Diglota browser extension popup.
 */

import { countSelectionWords } from '../vendor/text-utils.js';
import {
  TRUNCATION_WARNINGS,
  capSourceUrl,
  capTextWithMeta,
  capTitleHint,
} from './payload.js';
import { isUnsupportedUrl, MIN_SELECTION_WORDS } from './contracts.js';
import { CAPTURE_MODES, runCaptureBridge } from './capture-bridge.js';

export function buildSelectionInspectRequest(capture, { sourceUrl, titleValue = '' } = {}) {
  const selectionWords = countSelectionWords(capture?.selectionText);
  if (!capture?.selectionText || selectionWords < MIN_SELECTION_WORDS) {
    return { error: `Select at least ${MIN_SELECTION_WORDS} words on the page to weave a selection.` };
  }

  const capped = capTextWithMeta(capture.selectionText);
  const extraWarnings = capped.truncated ? [TRUNCATION_WARNINGS.text] : [];
  return {
    body: {
      text: capped.text,
      source_url: sourceUrl,
      title_hint: capTitleHint(titleValue || capture.title),
    },
    extraWarnings,
  };
}

export function buildPageInspectRequest(capture, { sourceUrl, titleEdited = false, titleValue = '' } = {}) {
  const extraWarnings = capture?.truncated ? [TRUNCATION_WARNINGS.page] : [];
  const titleHint = titleEdited ? capTitleHint(titleValue) : null;

  if (capture?.html) {
    return {
      body: {
        html: capture.html,
        source_url: sourceUrl,
        title_hint: titleHint,
      },
      extraWarnings,
    };
  }

  if (capture?.fallbackText) {
    const capped = capTextWithMeta(capture.fallbackText);
    if (capped.truncated) extraWarnings.push(TRUNCATION_WARNINGS.text);
    return {
      body: {
        text: capped.text,
        source_url: sourceUrl,
        title_hint: titleHint,
      },
      extraWarnings,
    };
  }

  return { error: 'No readable content found on this page.' };
}

export function buildInspectRequest({ mode, capture, titleValue = '', titleEdited = false } = {}) {
  const sourceUrl = capSourceUrl(capture?.url);
  if (mode === 'selection') {
    return buildSelectionInspectRequest(capture, { sourceUrl, titleValue });
  }
  return buildPageInspectRequest(capture, { sourceUrl, titleEdited, titleValue });
}

export function needsLazyFullPageCapture(mode, capture) {
  if (mode !== 'page' || !capture?.ok) return false;
  if (capture.html || capture.fallbackText || capture.fullCaptured) return false;
  return typeof capture.tabId === 'number';
}

export function mergeFullPageCapture(initialCapture, fullCapture) {
  return {
    ...initialCapture,
    ...fullCapture,
    selectionText: fullCapture.selectionText || initialCapture.selectionText || '',
    selectionCharCount: fullCapture.selectionCharCount || initialCapture.selectionCharCount || 0,
    fullCaptured: true,
  };
}

export async function captureFullPage(chromeApi, tabId) {
  try {
    const result = await runCaptureBridge(chromeApi, { tabId }, CAPTURE_MODES.CAPTURE);
    if (!result) {
      return { ok: false, code: 'empty_capture', reason: 'Page capture returned no result.' };
    }
    return { ...result, tabId, fullCaptured: true };
  } catch (err) {
    return {
      ok: false,
      code: 'script_blocked',
      reason: String(err?.message || 'This page restricts extension capture. Switch to Edit text to paste manually.'),
    };
  }
}

export async function probeActiveTab(chromeApi, tabId) {
  try {
    const probe = await runCaptureBridge(chromeApi, { tabId }, CAPTURE_MODES.PROBE);
    if (!probe) {
      return { ok: false, code: 'empty_capture', reason: 'Page capture returned no result.' };
    }
    return probe;
  } catch (err) {
    return {
      ok: false,
      code: 'script_blocked',
      reason: String(err?.message || 'This page restricts extension capture. Switch to Edit text to paste manually.'),
    };
  }
}

export async function captureActiveTabTwoPhase(chromeApi) {
  const [tab] = await chromeApi.tabs.query({ active: true, currentWindow: true });
  if (!tab || typeof tab.id !== 'number') {
    return { ok: false, code: 'no_tab', reason: 'No active browser tab found.' };
  }

  if (isUnsupportedUrl(String(tab.url || ''))) {
    return {
      ok: false,
      code: 'unsupported_page',
      reason: 'Browser internal pages cannot be captured. Open a regular webpage or switch to Edit text.',
    };
  }

  const probe = await probeActiveTab(chromeApi, tab.id);
  if (!probe.ok) return probe;

  if (countSelectionWords(probe.selectionText) >= MIN_SELECTION_WORDS) {
    return {
      ...probe,
      tabId: tab.id,
      html: '',
      fallbackText: '',
      truncated: false,
      fullCaptured: false,
    };
  }

  return captureFullPage(chromeApi, tab.id);
}
