/**
 * Reader #prose adaptive ruby and gloss trigger synchronization.
 *
 * Lives in components/ so components/shell.js can coordinate synchronous
 * preference updates without importing from views/ or introducing cycles.
 */

import { $, escapeHtml, extractPlainText } from '../lib/dom.js';
import { registeredReadingAidIds } from '../lib/language.js';

const AID_ADAPTIVE_CLASS_RE = /^aid-([a-z0-9_-]+)-adaptive$/i;
const AID_CLASS_RE = /^aid-([a-z0-9_-]+)$/i;
const SAFE_AID_ID_RE = /^[a-z0-9_-]+$/i;
const READING_AID_STYLE_ID = 'diglota-reading-aid-rules';
const NON_AID_ID_CLASSES = new Set(['peek', 'inline', 'inline-full', 'inline-bare']);
const proseAdaptiveRubyState = new WeakMap();
const proseAdaptiveGlossState = new WeakMap();

export function buildReadingAidVisibilityCss(aidIds = []) {
  const unique = [...new Set(
    (aidIds || [])
      .map((id) => String(id || '').trim().toLowerCase())
      .filter((id) => SAFE_AID_ID_RE.test(id)),
  )].sort();
  if (!unique.length) return '';
  const offSelectors = [];
  const adaptiveHideSelectors = [];
  const adaptiveRevealSelectors = [];
  for (const id of unique) {
    offSelectors.push(
      `body[data-aid-${id}="off"] ruby.aid-${id} > rt`,
      `body[data-aid-${id}="off"] .reading-aid.aid-${id}`,
      `body[data-aid-${id}="off"] .popover-aid.aid-${id}`,
      `body[data-aid-${id}="off"] .deck-aid.aid-${id}`,
    );
    adaptiveHideSelectors.push(
      `body[data-aid-${id}="adaptive"] .w.stage-mature ruby.aid-${id} > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby.aid-${id} > rt`,
    );
    adaptiveRevealSelectors.push(
      `body[data-aid-${id}="adaptive"] .w.stage-mature:hover ruby.aid-${id} > rt`,
      `body[data-aid-${id}="adaptive"] .w.stage-mature:focus-visible ruby.aid-${id} > rt`,
      `body[data-aid-${id}="adaptive"] .w.stage-mature.aid-peek ruby.aid-${id} > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby.aid-${id}:hover > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby.aid-${id}:focus-visible > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby.aid-${id}.aid-peek > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby:hover ruby.aid-${id} > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby:focus-visible ruby.aid-${id} > rt`,
      `body[data-aid-${id}="adaptive"] .en ruby.aid-peek ruby.aid-${id} > rt`,
    );
  }
  return [
    `${offSelectors.join(',\n')} { display: none; }`,
    `${adaptiveHideSelectors.join(',\n')} { opacity: 0; transition: opacity .15s ease; }`,
    `${adaptiveRevealSelectors.join(',\n')} { opacity: 1; }`,
  ].join('\n');
}

export function syncReadingAidStylesheet(aidIds = []) {
  if (typeof document === 'undefined' || !document.head || typeof document.createElement !== 'function') return;
  const css = buildReadingAidVisibilityCss(aidIds);
  let styleEl = typeof document.getElementById === 'function'
    ? document.getElementById(READING_AID_STYLE_ID)
    : null;
  if (!styleEl) {
    if (!css) return;
    styleEl = document.createElement('style');
    styleEl.id = READING_AID_STYLE_ID;
    document.head.appendChild?.(styleEl);
  }
  if (styleEl.textContent !== css) {
    styleEl.textContent = css;
  }
}

export function setAttrIfChanged(el, name, value) {
  if (typeof el?.setAttribute !== 'function') return;
  if (typeof el.getAttribute === 'function' && el.getAttribute(name) === value) return;
  el.setAttribute(name, value);
}

export function removeAttrIfPresent(el, name) {
  if (typeof el?.removeAttribute !== 'function') return;
  if (typeof el.hasAttribute === 'function' && !el.hasAttribute(name)) return;
  if (typeof el.hasAttribute !== 'function' && typeof el.getAttribute === 'function' && el.getAttribute(name) === null) {
    return;
  }
  el.removeAttribute(name);
}

export function isAdaptiveGlossActive(classList = typeof document !== 'undefined' ? document.body?.classList : null) {
  return Boolean(classList && typeof classList.contains === 'function' && classList.contains('gloss-adaptive'));
}

function getRecordedAdaptiveGlossState(proseEl) {
  if (!proseEl) return null;
  if (proseEl.dataset && typeof proseEl.dataset.adaptiveGlossActive === 'string') {
    return proseEl.dataset.adaptiveGlossActive;
  }
  return proseAdaptiveGlossState.has(proseEl) ? proseAdaptiveGlossState.get(proseEl) : null;
}

function recordAdaptiveGlossState(proseEl, key) {
  if (!proseEl) return;
  proseAdaptiveGlossState.set(proseEl, key);
  if (proseEl.dataset) {
    proseEl.dataset.adaptiveGlossActive = key;
  }
}

export function currentAdaptiveRubyKey(classList = typeof document !== 'undefined' ? document.body?.classList : null) {
  if (!classList || typeof classList.contains !== 'function') return '';
  const active = [];
  const seen = new Set();
  const addIfAdaptive = (kind) => {
    const id = String(kind || '').trim().toLowerCase();
    if (!id || seen.has(id)) return;
    if (classList.contains(`aid-${id}-adaptive`)) {
      seen.add(id);
      active.push(id);
    }
  };
  for (const kind of registeredReadingAidIds()) addIfAdaptive(kind);
  if (typeof classList[Symbol.iterator] === 'function') {
    for (const cls of classList) {
      const match = String(cls || '').match(AID_ADAPTIVE_CLASS_RE);
      if (match) addIfAdaptive(match[1]);
    }
  }
  return active.join(',');
}

function getRecordedAdaptiveRubyKey(proseEl) {
  if (!proseEl) return null;
  if (proseEl.dataset && typeof proseEl.dataset.adaptiveRubyKey === 'string') {
    return proseEl.dataset.adaptiveRubyKey;
  }
  return proseAdaptiveRubyState.has(proseEl) ? proseAdaptiveRubyState.get(proseEl) : null;
}

function recordAdaptiveRubyKey(proseEl, key) {
  if (!proseEl) return;
  proseAdaptiveRubyState.set(proseEl, key);
  if (proseEl.dataset) {
    proseEl.dataset.adaptiveRubyKey = key;
  }
}

function rubyAidKindOf(rubyEl) {
  const fromData = rubyEl?.dataset?.aidKind;
  if (fromData) return fromData;
  const classList = rubyEl?.classList;
  if (classList) {
    if (typeof classList[Symbol.iterator] === 'function') {
      for (const cls of classList) {
        const match = String(cls || '').match(AID_CLASS_RE);
        if (match && !NON_AID_ID_CLASSES.has(match[1].toLowerCase())) {
          return match[1].toLowerCase();
        }
      }
    }
    for (const kind of registeredReadingAidIds()) {
      if (classList.contains?.(`aid-${kind}`)) return kind;
    }
  }
  if (typeof rubyEl?.className === 'string' && rubyEl.className) {
    for (const cls of rubyEl.className.split(/\s+/)) {
      const match = cls.match(AID_CLASS_RE);
      if (match && !NON_AID_ID_CLASSES.has(match[1].toLowerCase())) {
        return match[1].toLowerCase();
      }
    }
  }
  return '';
}

function isNestedRuby(rubyEl) {
  if (!rubyEl) return false;
  if (typeof rubyEl.parentElement?.closest === 'function') {
    return Boolean(rubyEl.parentElement.closest('ruby'));
  }
  let parent = rubyEl.parentNode;
  while (parent) {
    if (String(parent.tagName || '').toUpperCase() === 'RUBY') return true;
    parent = parent.parentNode;
  }
  return false;
}

function collectNestedRubies(rubyEl, out = []) {
  if (!rubyEl) return out;
  if (typeof rubyEl.querySelectorAll === 'function') {
    const found = [...rubyEl.querySelectorAll('ruby')];
    if (found.length) {
      out.push(...found);
      return out;
    }
  }
  const children = rubyEl.childNodes || rubyEl.children;
  if (children && typeof children[Symbol.iterator] === 'function') {
    for (const child of children) {
      if (String(child?.tagName || '').toUpperCase() === 'RUBY') {
        out.push(child);
      }
      collectNestedRubies(child, out);
    }
  }
  return out;
}

function clearAdaptiveRubyTriggerAttrs(rubyEl) {
  removeAttrIfPresent(rubyEl, 'tabindex');
  removeAttrIfPresent(rubyEl, 'role');
  removeAttrIfPresent(rubyEl, 'aria-expanded');
  removeAttrIfPresent(rubyEl, 'aria-label');
  if (rubyEl.classList?.contains?.('aid-peek')) {
    rubyEl.classList.remove('aid-peek');
  }
}

function rubyBaseTextOf(rubyEl) {
  const cached = rubyEl?.dataset?.aidBase;
  if (typeof cached === 'string' && cached.trim()) return cached.trim();
  const extracted = String(extractPlainText(rubyEl) || '').trim();
  if (extracted && rubyEl?.dataset) {
    rubyEl.dataset.aidBase = extracted;
  }
  return extracted;
}

export function syncAdaptiveRubyTriggers(root = typeof document !== 'undefined' ? document : null) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  const bodyClasses = typeof document !== 'undefined' ? document.body?.classList : null;
  const adaptiveKey = currentAdaptiveRubyKey(bodyClasses);
  const adaptiveKinds = new Set(adaptiveKey ? adaptiveKey.split(',') : []);
  const selector = root.id === 'prose' ? '.en ruby' : '#prose .en ruby';

  root.querySelectorAll(selector).forEach((rubyEl) => {
    if (isNestedRuby(rubyEl)) {
      clearAdaptiveRubyTriggerAttrs(rubyEl);
      return;
    }
    const matchedKinds = [];
    const seenKinds = new Set();
    for (const candidate of [rubyEl, ...collectNestedRubies(rubyEl)]) {
      const kind = rubyAidKindOf(candidate);
      if (kind && adaptiveKinds.has(kind) && !seenKinds.has(kind)) {
        seenKinds.add(kind);
        matchedKinds.push(kind);
      }
    }
    if (matchedKinds.length > 0) {
      const baseText = rubyBaseTextOf(rubyEl);
      const expanded = String(Boolean(rubyEl.classList?.contains?.('aid-peek')));
      const kindLabel = matchedKinds.join(' and ');
      const label = baseText ? `Toggle ${kindLabel} reading for ${baseText}` : `Toggle ${kindLabel} reading`;
      setAttrIfChanged(rubyEl, 'tabindex', '0');
      setAttrIfChanged(rubyEl, 'role', 'button');
      setAttrIfChanged(rubyEl, 'aria-expanded', expanded);
      setAttrIfChanged(rubyEl, 'aria-label', label);
    } else {
      clearAdaptiveRubyTriggerAttrs(rubyEl);
    }
  });

  const proseEl = root.id === 'prose'
    ? root
    : (typeof root.querySelector === 'function' ? root.querySelector('#prose') : null);
  if (proseEl) {
    recordAdaptiveRubyKey(proseEl, adaptiveKey);
  }
}

function glossWordLabelOf(glossEl) {
  const cached = glossEl?.dataset?.glossWord;
  if (typeof cached === 'string' && cached.trim()) return cached.trim();
  const prev = glossEl?.previousElementSibling;
  if (prev && prev.classList?.contains?.('es')) {
    const extracted = String(extractPlainText(prev) || '').trim();
    if (extracted && glossEl?.dataset) {
      glossEl.dataset.glossWord = extracted;
    }
    return extracted;
  }
  return '';
}

export const ADAPTIVE_GLOSS_TITLE = 'Known word — hover or tap to peek';

export function adaptiveGlossTriggerAttrs(wordLabel = '', expanded = false) {
  const cleanLabel = String(wordLabel || '').trim();
  return {
    tabindex: '0',
    role: 'button',
    'aria-expanded': String(Boolean(expanded)),
    'aria-label': cleanLabel ? `Toggle gloss for ${cleanLabel}` : 'Toggle gloss',
    title: ADAPTIVE_GLOSS_TITLE,
  };
}

export function adaptiveGlossTriggerAttrString(wordLabel = '', expanded = false) {
  const attrs = adaptiveGlossTriggerAttrs(wordLabel, expanded);
  return Object.entries(attrs)
    .map(([name, value]) => ` ${name}="${escapeHtml(value)}"`)
    .join('');
}

export function applyAdaptiveGlossTrigger(glossEl, active, wordLabel = '') {
  if (!glossEl) return;
  if (active) {
    const resolvedLabel = String(wordLabel || '').trim() || glossWordLabelOf(glossEl);
    const expanded = Boolean(
      glossEl.classList?.contains?.('gloss-peek') || glossEl.classList?.contains?.('aid-peek'),
    );
    const attrs = adaptiveGlossTriggerAttrs(resolvedLabel, expanded);
    for (const [name, value] of Object.entries(attrs)) {
      setAttrIfChanged(glossEl, name, value);
    }
    return;
  }
  removeAttrIfPresent(glossEl, 'tabindex');
  removeAttrIfPresent(glossEl, 'role');
  removeAttrIfPresent(glossEl, 'aria-expanded');
  removeAttrIfPresent(glossEl, 'aria-label');
  removeAttrIfPresent(glossEl, 'title');
  if (glossEl.classList?.contains?.('gloss-peek')) {
    glossEl.classList.remove('gloss-peek');
  }
  if (glossEl.classList?.contains?.('aid-peek')) {
    glossEl.classList.remove('aid-peek');
  }
}

export function syncAdaptiveGlossTriggers(root = typeof document !== 'undefined' ? document : null) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  const bodyClasses = typeof document !== 'undefined' ? document.body?.classList : null;
  const adaptive = isAdaptiveGlossActive(bodyClasses);
  const selector = root.id === 'prose' ? '.gloss.gloss-known' : '#prose .gloss.gloss-known';

  root.querySelectorAll(selector).forEach((glossEl) => {
    applyAdaptiveGlossTrigger(glossEl, adaptive);
  });

  const proseEl = root.id === 'prose'
    ? root
    : (typeof root.querySelector === 'function' ? root.querySelector('#prose') : null);
  if (proseEl) {
    recordAdaptiveGlossState(proseEl, adaptive ? '1' : '0');
  }
}

export function syncAdaptiveProseTriggers(prevAdaptiveKey, prevAdaptiveGloss) {
  if (typeof document === 'undefined') return;
  const bodyClasses = document.body?.classList;
  const nextAdaptiveKey = currentAdaptiveRubyKey(bodyClasses);
  const nextAdaptiveGloss = isAdaptiveGlossActive(bodyClasses);
  const nextAdaptiveGlossKey = nextAdaptiveGloss ? '1' : '0';
  const prose = $('#prose');
  if (prevAdaptiveKey !== nextAdaptiveKey || (prose && getRecordedAdaptiveRubyKey(prose) !== nextAdaptiveKey)) {
    syncAdaptiveRubyTriggers();
  }
  if (prevAdaptiveGloss !== nextAdaptiveGloss || (prose && getRecordedAdaptiveGlossState(prose) !== nextAdaptiveGlossKey)) {
    syncAdaptiveGlossTriggers();
  }
}
