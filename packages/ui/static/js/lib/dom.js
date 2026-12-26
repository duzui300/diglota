/**
 * DOM, formatting, and sanitization helpers.
 */

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export const escapeHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export const escapeRegExp = (text) => String(text ?? '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * Validate external article/source URLs before putting them in <a href>.
 * Blocks javascript:, data:, vbscript:, and malformed URLs.
 */
export function safeHttpUrl(url) {
  const raw = String(url || '').trim();
  if (!raw) return '';
  try {
    const parsed = new URL(raw);
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') ? parsed.href : '';
  } catch {
    return '';
  }
}

export const STRIP_AID_SELECTOR = '.gloss, .sent-play, rt, rp, .reading-aid, .ipa-cue';

/**
 * Extract plain readable text from a DOM node while stripping inline glosses,
 * sentence play buttons, ruby readings (<rt>/<rp>), and reading/IPA aids.
 */
export function extractPlainText(node) {
  if (!node) return '';
  if (typeof node === 'string') return node.replace(/\s+/g, ' ').trim();
  if (node.nodeType === 3) return String(node.textContent || '').replace(/\s+/g, ' ').trim();
  if (typeof node.cloneNode !== 'function') {
    return String(node.textContent || '').replace(/\s+/g, ' ').trim();
  }
  const clone = node.cloneNode(true);
  if (typeof clone.querySelectorAll === 'function') {
    clone.querySelectorAll(STRIP_AID_SELECTOR).forEach((el) => el.remove());
  }
  return String(clone.textContent || '').replace(/\s+/g, ' ').trim();
}

/**
 * Extract plain text from a browser Selection, stripping ruby annotations and aids.
 */
export function extractSelectionPlainText(selection) {
  if (!selection) return '';
  if (typeof selection.rangeCount === 'number' && selection.rangeCount > 0 && typeof document !== 'undefined') {
    try {
      const container = document.createElement('div');
      for (let i = 0; i < selection.rangeCount; i += 1) {
        container.appendChild(selection.getRangeAt(i).cloneContents());
      }
      return extractPlainText(container);
    } catch {
      // Fall through to selection.toString()
    }
  }
  return String(selection.toString ? selection.toString() : '').replace(/\s+/g, ' ').trim();
}

function collectTextNodes(root, out = []) {
  if (!root) return out;
  if (root.nodeType === 3) {
    out.push(root);
    return out;
  }
  if (typeof document !== 'undefined' && typeof document.createTreeWalker === 'function' && typeof NodeFilter !== 'undefined') {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let current;
    while ((current = walker.nextNode())) out.push(current);
    return out;
  }
  const children = root.childNodes || [];
  for (let i = 0; i < children.length; i += 1) {
    collectTextNodes(children[i], out);
  }
  return out;
}

function elementForNode(node) {
  if (!node) return null;
  return node.nodeType === 1 ? node : (node.parentElement || node.parentNode || null);
}

function isStrippedAidNode(node) {
  const el = elementForNode(node);
  return Boolean(el && typeof el.closest === 'function' && el.closest(STRIP_AID_SELECTOR));
}

function bilingualRoleForNode(node) {
  const el = elementForNode(node);
  if (!el || typeof el.closest !== 'function') return null;
  const span = el.closest('.es, .en');
  if (!span) return null;
  return span.classList?.contains?.('es') ? 'target' : 'base';
}

function appendBilingualPiece(rawRuns, role, piece) {
  if (!piece) return;
  if (!role) {
    if (!piece.trim() && rawRuns.length) {
      rawRuns[rawRuns.length - 1].raw += piece;
    }
    return;
  }
  const last = rawRuns[rawRuns.length - 1];
  if (last && last.role === role) {
    last.raw += piece;
  } else {
    rawRuns.push({ role, raw: piece });
  }
}

/**
 * Extract readable plain text and ordered `{ role: 'target' | 'base', text }` runs
 * from a live browser Selection by inspecting `.es`/`.en` DOM ancestry while
 * skipping nodes matching `STRIP_AID_SELECTOR`.
 */
export function extractSelectionBilingual(selection) {
  if (!selection || selection.isCollapsed) return { text: '', runs: [] };
  if (typeof selection.rangeCount !== 'number' || selection.rangeCount <= 0 || typeof selection.getRangeAt !== 'function') {
    return { text: extractSelectionPlainText(selection), runs: [] };
  }

  const textParts = [];
  const rawRuns = [];
  let sawLiveRange = false;

  for (let i = 0; i < selection.rangeCount; i += 1) {
    let range;
    try {
      range = selection.getRangeAt(i);
    } catch {
      continue;
    }
    if (!range || range.collapsed) continue;
    const ancestor = range.commonAncestorContainer;
    if (!ancestor) continue;
    sawLiveRange = true;

    if (ancestor.nodeType === 3) {
      if (isStrippedAidNode(ancestor)) continue;
      const raw = String(ancestor.textContent || '');
      const start = Math.max(0, Number(range.startOffset) || 0);
      const end = Math.min(raw.length, typeof range.endOffset === 'number' ? range.endOffset : raw.length);
      if (end <= start) continue;
      const piece = raw.slice(start, end);
      textParts.push(piece);
      appendBilingualPiece(rawRuns, bilingualRoleForNode(ancestor), piece);
      continue;
    }

    const textNodes = collectTextNodes(ancestor);
    const hasIntersects = typeof range.intersectsNode === 'function';
    let inBounds = !range.startContainer || range.startContainer.nodeType !== 3;
    for (const textNode of textNodes) {
      if (hasIntersects) {
        let intersects = false;
        try {
          intersects = Boolean(range.intersectsNode(textNode));
        } catch {
          intersects = false;
        }
        if (!intersects) continue;
      } else {
        if (textNode === range.startContainer) inBounds = true;
        if (!inBounds) continue;
      }

      const raw = String(textNode.textContent || '');
      const start = textNode === range.startContainer ? Math.max(0, Number(range.startOffset) || 0) : 0;
      const end = textNode === range.endContainer
        ? Math.min(raw.length, typeof range.endOffset === 'number' ? range.endOffset : raw.length)
        : raw.length;
      if (end > start && !isStrippedAidNode(textNode)) {
        const piece = raw.slice(start, end);
        textParts.push(piece);
        appendBilingualPiece(rawRuns, bilingualRoleForNode(textNode), piece);
      }

      if (!hasIntersects && textNode === range.endContainer) {
        inBounds = false;
        break;
      }
    }
  }

  if (!sawLiveRange) {
    return { text: extractSelectionPlainText(selection), runs: [] };
  }

  const text = textParts.join('').replace(/\s+/g, ' ').trim();
  const runs = [];
  for (const item of rawRuns) {
    const cleaned = item.raw.replace(/\s+/g, ' ').trim();
    if (!cleaned) continue;
    const prev = runs[runs.length - 1];
    if (prev && prev.role === item.role) {
      prev.text = `${prev.text} ${cleaned}`.replace(/\s+/g, ' ').trim();
    } else {
      runs.push({ role: item.role, text: cleaned });
    }
  }
  return { text, runs };
}

export const fold = (text) => String(text ?? '').toLowerCase()
  .normalize('NFD').replace(/\p{M}/gu, '');

/* The corpus and the tutor both write light markdown inside prose -- grammar
   notes quote **será** and *volverse*, vocabulary examples quote the lesson.
   Escape first, then re-introduce only the inline tags we intend, so article
   text can never inject markup. */
export function mdInline(text) {
  return escapeHtml(text)
    .replace(/\{([^{}|\n]+)\|([^{}|\n]+)\}/g, (_, base, aid) => {
      const b = base.trim();
      const a = aid.trim();
      if (!b) return '';
      if (!a) return b;
      return `<ruby>${b}<rp>(</rp><rt class="reading-aid">${a}</rt><rp>)</rp></ruby>`;
    })
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

/* Explanations come back as a handful of `- **Label:** text` lines. Rendered as
   plain text the dashes read as punctuation soup in a narrow panel, so leading
   bullets become actual list rows. */
export function mdBlock(text) {
  return String(text || '').split(/\n+/).map((line) => {
    const trimmed = line.trim();
    if (!trimmed) return '';
    const bullet = trimmed.match(/^[-*]\s+(.*)$/);
    return bullet ? `<div class="li">${mdInline(bullet[1])}</div>` : `<div>${mdInline(trimmed)}</div>`;
  }).join('');
}

export function shortenText(text, max) {
  const value = String(text || '');
  if (value.length <= max) return value;
  return `${value.slice(0, max).replace(/\s+\S*$/, '')}…`;
}

export function hostOf(url) {
  try { return new URL(url).host.replace(/^www\./, ''); } catch { return url; }
}

const announceTimers = { polite: null, assertive: null };

function ensureLiveRegion(politeness) {
  if (typeof document === 'undefined' || !document.body) return null;
  const isAssertive = politeness === 'assertive';
  const id = isAssertive ? 'live-assertive' : 'live-polite';
  let region = document.getElementById(id);
  if (region) return region;
  region = document.createElement('div');
  region.id = id;
  region.className = 'sr-only';
  region.setAttribute('role', isAssertive ? 'alert' : 'status');
  region.setAttribute('aria-live', isAssertive ? 'assertive' : 'polite');
  region.setAttribute('aria-atomic', 'true');
  region.setAttribute('data-live-announcer', isAssertive ? 'assertive' : 'polite');
  document.body.appendChild(region);
  return region;
}

export function announce(message, { politeness = 'polite' } = {}) {
  const text = String(message ?? '').trim();
  if (!text) return;
  const level = politeness === 'assertive' ? 'assertive' : 'polite';
  const region = ensureLiveRegion(level);
  if (!region) return;
  if (announceTimers[level] !== null) {
    clearTimeout(announceTimers[level]);
    announceTimers[level] = null;
  }
  // Clear first and reinsert asynchronously so repeated identical messages still announce.
  region.textContent = '';
  const commit = () => {
    announceTimers[level] = null;
    region.textContent = text;
  };
  if (typeof requestAnimationFrame === 'function') {
    announceTimers[level] = setTimeout(() => {
      requestAnimationFrame(commit);
    }, 16);
  } else {
    announceTimers[level] = setTimeout(commit, 16);
  }
}

export function prefersReducedMotion() {
  return typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && Boolean(window.matchMedia('(prefers-reduced-motion: reduce)')?.matches);
}

export function scrollIntoViewRespectingMotion(el, options = {}) {
  if (!el || typeof el.scrollIntoView !== 'function') return;
  const opts = options && typeof options === 'object' ? { ...options } : {};
  if (opts.behavior === 'smooth' && prefersReducedMotion()) {
    opts.behavior = 'auto';
  }
  el.scrollIntoView(opts);
}

export function toast(message, kind = '') {
  announce(message, { politeness: kind === 'err' ? 'assertive' : 'polite' });
  const container = $('#toasts');
  if (!container) return;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.append(el);
  setTimeout(() => {
    el.remove();
  }, kind === 'err' ? 5200 : 2600);
}

/**
 * Synchronize `.active` class and `aria-pressed` state across a group of toggle buttons.
 */
export function syncToggleGroup(buttons, isActive) {
  const list = Array.isArray(buttons) ? buttons : [...(buttons || [])];
  list.forEach((btn, index) => {
    if (!btn) return;
    const active = typeof isActive === 'function' ? Boolean(isActive(btn, index)) : btn === isActive;
    if (btn.classList && typeof btn.classList.toggle === 'function') {
      btn.classList.toggle('active', active);
    }
    if (typeof btn.setAttribute === 'function') {
      btn.setAttribute('aria-pressed', String(active));
    }
  });
}

const fieldErrorClearers = new WeakMap();

function mergeDescribedBy(field, errorId) {
  if (!field || !errorId || typeof field.getAttribute !== 'function' || typeof field.setAttribute !== 'function') return;
  const existing = String(field.getAttribute('aria-describedby') || '').trim();
  const tokens = existing ? existing.split(/\s+/).filter(Boolean) : [];
  if (!tokens.includes(errorId)) {
    tokens.push(errorId);
    field.setAttribute('aria-describedby', tokens.join(' '));
  }
}

function removeDescribedBy(field, errorId) {
  if (!field || !errorId || typeof field.getAttribute !== 'function') return;
  const existing = String(field.getAttribute('aria-describedby') || '').trim();
  if (!existing) return;
  const tokens = existing.split(/\s+/).filter((token) => token && token !== errorId);
  if (tokens.length && typeof field.setAttribute === 'function') {
    field.setAttribute('aria-describedby', tokens.join(' '));
  } else if (typeof field.removeAttribute === 'function') {
    field.removeAttribute('aria-describedby');
  }
}

/**
 * Clear inline validation error state from a form field and its associated error element.
 */
export function clearFieldError(field, errorEl, { hide = true, clearText = true } = {}) {
  const errorId = errorEl && errorEl.id ? String(errorEl.id) : '';
  if (field) {
    if (typeof field.removeAttribute === 'function') {
      field.removeAttribute('aria-invalid');
    }
    if (errorId) {
      removeDescribedBy(field, errorId);
    }
    const prev = fieldErrorClearers.get(field);
    if (prev && typeof field.removeEventListener === 'function') {
      field.removeEventListener('input', prev);
      field.removeEventListener('change', prev);
    }
    fieldErrorClearers.delete(field);
  }
  if (errorEl) {
    if (clearText) errorEl.textContent = '';
    if (hide) errorEl.hidden = true;
  }
}

const ARIA_INVALID_ROLES = new Set([
  'application',
  'checkbox',
  'combobox',
  'gridcell',
  'listbox',
  'radiogroup',
  'slider',
  'spinbutton',
  'textbox',
  'tree',
  'treegrid',
]);

function supportsAriaInvalid(el) {
  if (!el) return false;
  const tag = el.tagName ? String(el.tagName).toUpperCase() : '';
  const role = typeof el.getAttribute === 'function'
    ? String(el.getAttribute('role') || '').trim().toLowerCase()
    : '';
  if (role) return ARIA_INVALID_ROLES.has(role);
  return tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA' || !tag;
}

/**
 * Mark a form field invalid, link its inline error message via `aria-describedby`,
 * optionally focus the field, and automatically clear the invalid state on user input.
 */
export function setFieldError(field, errorEl, message, { focus = true, hideOnClear = true, clearTextOnClear = true } = {}) {
  const text = String(message ?? '').trim();
  if (errorEl) {
    errorEl.textContent = text;
    errorEl.hidden = false;
  }
  if (field) {
    if (typeof field.setAttribute === 'function' && supportsAriaInvalid(field)) {
      field.setAttribute('aria-invalid', 'true');
    }
    if (errorEl && errorEl.id) {
      mergeDescribedBy(field, String(errorEl.id));
    }
    const prev = fieldErrorClearers.get(field);
    if (prev && typeof field.removeEventListener === 'function') {
      field.removeEventListener('input', prev);
      field.removeEventListener('change', prev);
    }
    if (typeof field.addEventListener === 'function') {
      const onEdit = () => {
        clearFieldError(field, errorEl, { hide: hideOnClear, clearText: clearTextOnClear });
      };
      fieldErrorClearers.set(field, onEdit);
      field.addEventListener('input', onEdit);
      field.addEventListener('change', onEdit);
    }
    if (focus && typeof field.focus === 'function') {
      field.focus();
    }
  }
}

/**
 * Bind a two-step destructive confirmation to a button without an auto-disarm timer.
 * First activation arms the button, updates its label/aria-label, and announces the prompt.
 * Pressing Escape, clicking outside the button, or calling destroy() disarms it cleanly.
 */
export function bindConfirmAction(button, {
  confirmText,
  confirmAriaLabel = '',
  confirmTitle = '',
  announceMessage = '',
  onConfirm,
  stopPropagation = false,
} = {}) {
  if (!button || typeof button.addEventListener !== 'function') {
    return { disarm: () => {}, destroy: () => {} };
  }
  const defaults = {
    text: button.textContent || '',
    ariaLabel: typeof button.getAttribute === 'function' ? button.getAttribute('aria-label') : null,
    title: button.title || '',
  };
  let docBound = false;

  const unbindDoc = () => {
    if (!docBound || typeof document === 'undefined' || typeof document.removeEventListener !== 'function') return;
    docBound = false;
    document.removeEventListener('keydown', onDocKeydown, true);
    document.removeEventListener('click', onDocClick, true);
  };

  const disarm = () => {
    unbindDoc();
    if (button.dataset) button.dataset.armed = '0';
    if (button.classList) button.classList.remove('danger');
    button.textContent = defaults.text;
    if (defaults.ariaLabel !== null && typeof button.setAttribute === 'function') {
      button.setAttribute('aria-label', defaults.ariaLabel);
    } else if (defaults.ariaLabel === null && typeof button.removeAttribute === 'function') {
      button.removeAttribute('aria-label');
    }
    button.title = defaults.title;
  };

  const onDocKeydown = (event) => {
    if (event.key !== 'Escape') return;
    if (button.isConnected === false || button.dataset?.armed !== '1') {
      unbindDoc();
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    disarm();
  };

  const onDocClick = (event) => {
    if (button.isConnected === false || button.dataset?.armed !== '1') {
      unbindDoc();
      return;
    }
    const target = event.target;
    if (target === button || (typeof button.contains === 'function' && button.contains(target))) return;
    disarm();
  };

  const bindDoc = () => {
    if (docBound || typeof document === 'undefined' || typeof document.addEventListener !== 'function') return;
    docBound = true;
    document.addEventListener('keydown', onDocKeydown, true);
    document.addEventListener('click', onDocClick, true);
  };

  const onClick = async (event) => {
    if (stopPropagation && event && typeof event.stopPropagation === 'function') {
      event.stopPropagation();
    }
    if (button.dataset?.armed !== '1') {
      if (button.dataset) button.dataset.armed = '1';
      if (button.classList) button.classList.add('danger');
      if (confirmText) button.textContent = confirmText;
      const nextAria = typeof confirmAriaLabel === 'function' ? confirmAriaLabel() : confirmAriaLabel;
      if (nextAria && typeof button.setAttribute === 'function') {
        button.setAttribute('aria-label', nextAria);
      }
      if (confirmTitle) button.title = confirmTitle;
      const msg = typeof announceMessage === 'function'
        ? announceMessage()
        : (announceMessage || nextAria || confirmText);
      if (msg) announce(msg);
      bindDoc();
      return;
    }
    unbindDoc();
    if (typeof onConfirm === 'function') {
      await onConfirm(event, { disarm });
    }
  };

  button.addEventListener('click', onClick);

  return {
    disarm,
    destroy: () => {
      unbindDoc();
      if (typeof button.removeEventListener === 'function') {
        button.removeEventListener('click', onClick);
      }
    },
  };
}

