/**
 * Capture view presenter and pure formatting helpers for the popup.
 * Sole DOM owner of #clip-warnings and .clip-duplicate-notice.
 */

import { $, escapeHtml, hostOf } from '../vendor/dom.js';
import { setAriaDisabled } from '../vendor/busy-action.js';
import { countSelectionWords, setLangAttr } from '../vendor/text-utils.js';
import { MIN_SELECTION_WORDS } from './contracts.js';

export function buildDuplicateUrl(baseUrl, slug) {
  const base = String(baseUrl || '').replace(/\/+$/, '');
  const encodedSlug = encodeURIComponent(slug);
  return base ? `${base}/#/read/${encodedSlug}` : `#/read/${encodedSlug}`;
}

export function buildDuplicateNoticeHtml(duplicate, baseUrl, { lang = '' } = {}) {
  if (!duplicate || !duplicate.slug) return null;
  const url = buildDuplicateUrl(baseUrl, duplicate.slug);
  const title = duplicate.title || duplicate.slug;
  const langSubtag = setLangAttr(null, duplicate.lang || duplicate.base_lang || lang);
  const langAttr = langSubtag ? ` lang="${escapeHtml(langSubtag)}"` : '';
  const html = `<div class="clip-duplicate-notice">Already in your library: <a href="${escapeHtml(url)}" target="_blank" rel="noopener" dir="auto"${langAttr} data-open-duplicate-lesson="${escapeHtml(duplicate.slug)}"><bdi>${escapeHtml(title)}</bdi></a>. You can still weave a new copy.</div>`;
  return { html, url, title };
}

export function formatInspectMetaText(inspect, fallbackUrl = '') {
  const parts = [];
  if (typeof inspect?.words === 'number') {
    parts.push(`${inspect.words.toLocaleString()} words`);
  }
  if (typeof inspect?.paragraphs === 'number') {
    parts.push(`${inspect.paragraphs} paragraphs`);
  }
  const sourceUrl = inspect?.source_url || inspect?.canonical_url || fallbackUrl;
  if (sourceUrl) {
    parts.push(hostOf(sourceUrl));
  }
  return parts.join(' · ');
}

export function formatEditModeMetaText(rawText, captureUrl = '') {
  const words = countSelectionWords(rawText);
  const host = captureUrl ? ` · ${hostOf(captureUrl)}` : '';
  return `${words.toLocaleString()} words (edited)${host}`;
}

export function describeSelectionHint(captured) {
  const selectionWords = countSelectionWords(captured?.selectionText);
  const isOk = Boolean(captured && captured.ok);
  const hasSelection = Boolean(isOk && captured.selectionText && selectionWords >= MIN_SELECTION_WORDS);
  const hasChars = selectionWords > 0 || (captured?.selectionCharCount || 0) > 0;
  const hasShortSelection = Boolean(isOk && !hasSelection && hasChars);

  let hintText = '';
  if (hasShortSelection) {
    hintText = selectionWords > 0
      ? `Selection has ${selectionWords} ${selectionWords === 1 ? 'word' : 'words'} — select at least ${MIN_SELECTION_WORDS} words to weave a selection.`
      : `Selection is too short — select at least ${MIN_SELECTION_WORDS} words to weave a selection.`;
  }

  return { hasSelection, hasShortSelection, hintText };
}

function attachDuplicateLinkHandler(warningsEl, duplicateUrl, query, chromeApi) {
  const dupLink = query('[data-open-duplicate-lesson]', warningsEl);
  const canOpenTab = typeof chromeApi?.tabs?.create === 'function' && /^https?:\/\//i.test(duplicateUrl);
  if (!dupLink || !canOpenTab) return;
  dupLink.addEventListener('click', (event) => {
    event.preventDefault();
    chromeApi.tabs.create({ url: duplicateUrl });
  });
}

function syncWarningAnnouncements(feedback, list, duplicateInfo) {
  if (duplicateInfo) {
    feedback.announceOnce(
      'clip-duplicate',
      `Already in your library: matches ${duplicateInfo.title}. You can still weave a new copy.`,
      { politeness: 'polite' },
    );
  } else {
    feedback.clearAnnouncement('clip-duplicate');
  }

  if (list.length) {
    feedback.announceOnce('clip-warnings', list.join(' '), { politeness: 'assertive' });
  } else {
    feedback.clearAnnouncement('clip-warnings');
  }
}

function buildWarningsMarkup(list, duplicateInfo) {
  const items = list.map((item) => `<div>${escapeHtml(item)}</div>`);
  if (duplicateInfo) items.push(duplicateInfo.html);
  return items.join('');
}

export function createPopupCaptureView({
  doc = null,
  store,
  feedback,
  chromeApi = null,
} = {}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  let activeWarnings = [];

  function renderWarnings(warnings = [], duplicate = null, { lang = '' } = {}) {
    activeWarnings = Array.isArray(warnings) ? warnings.filter(Boolean) : [];
    const warningsEl = query('#clip-warnings');
    if (!warningsEl) return;

    const resolvedLang = lang || store?.getInspect?.()?.lang || '';
    const duplicateInfo = buildDuplicateNoticeHtml(duplicate, store.getBaseUrl(), { lang: resolvedLang });
    syncWarningAnnouncements(feedback, activeWarnings, duplicateInfo);

    if (activeWarnings.length || duplicateInfo) {
      warningsEl.hidden = false;
      warningsEl.innerHTML = buildWarningsMarkup(activeWarnings, duplicateInfo);
      if (duplicateInfo) {
        attachDuplicateLinkHandler(warningsEl, duplicateInfo.url, query, chromeApi);
      }
      return;
    }

    warningsEl.hidden = true;
    warningsEl.innerHTML = '';
  }

  function clearDuplicateNotice() {
    renderWarnings(activeWarnings, null);
  }

  function renderMetaText(text) {
    const metaEl = query('#clip-meta');
    if (metaEl) metaEl.textContent = text;
  }

  function clearExcerpt() {
    const excerptBox = query('#excerpt-box');
    const excerptText = query('#clip-excerpt');
    if (excerptBox) excerptBox.hidden = true;
    if (!excerptText) return;
    excerptText.textContent = '';
    excerptText.removeAttribute?.('lang');
    excerptText.removeAttribute?.('dir');
  }

  function renderExcerpt(inspect, mode) {
    const excerptBox = query('#excerpt-box');
    const excerptText = query('#clip-excerpt');
    if (!excerptBox || !excerptText) return;

    if (!inspect?.excerpt || mode === 'edit') {
      clearExcerpt();
      return;
    }

    excerptBox.hidden = false;
    excerptText.textContent = inspect.excerpt;
    setLangAttr(excerptText, inspect.lang);
    excerptText.setAttribute?.('dir', 'auto');
  }

  function renderSelectionHint(captured) {
    const selBtn = query('[data-mode="selection"]', query('#mode-chips'));
    const hint = query('#selection-hint');
    const { hasSelection, hasShortSelection, hintText } = describeSelectionHint(captured);

    if (selBtn) setAriaDisabled(selBtn, !hasSelection);
    if (!hint) {
      if (hasShortSelection) {
        feedback?.announceOnce?.('selection-hint', hintText, { politeness: 'polite' });
      } else {
        feedback?.clearAnnouncement?.('selection-hint');
      }
      return hasSelection;
    }

    hint.textContent = hasShortSelection ? hintText : '';
    hint.hidden = !hasShortSelection;
    if (hasShortSelection) {
      selBtn?.setAttribute?.('aria-describedby', 'selection-hint');
      feedback?.announceOnce?.('selection-hint', hintText, { politeness: 'polite' });
    } else {
      selBtn?.removeAttribute?.('aria-describedby');
      feedback?.clearAnnouncement?.('selection-hint');
    }
    return hasSelection;
  }

  return {
    renderWarnings,
    clearDuplicateNotice,
    renderMetaText,
    renderExcerpt,
    clearExcerpt,
    renderSelectionHint,
  };
}
