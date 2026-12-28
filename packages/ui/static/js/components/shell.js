/**
 * App-shell DOM synchronization for top-bar controls, reading-mode body
 * classes, due-pill counters, and active language-pair labels.
 */

import { $, $$, escapeHtml, extractPlainText, syncToggleGroup } from '../lib/dom.js';
import { getEffectiveReadingAidPair, registerShellHooks } from '../lib/state.js';
import { applyThemeToDocument } from '../lib/theme.js';
import {
  baseCode,
  baseName,
  getAllSupportedPairs,
  getAvailablePairs,
  getAvailableProfiles,
  getLanguagePair,
  pairLabel,
  registeredReadingAidIds,
  targetCode,
  targetName,
} from '../lib/language.js';

export function clearReadingModeClasses() {
  if (typeof document === 'undefined' || !document.body?.classList) return;
  document.body.classList.remove('reading-mode-fade', 'reading-mode-target');
}

const AID_MODE_CLASS_RE = /^aid-([a-z0-9_-]+)-(adaptive|all|off|on)$/i;
const AID_ADAPTIVE_CLASS_RE = /^aid-([a-z0-9_-]+)-adaptive$/i;
const AID_CLASS_RE = /^aid-([a-z0-9_-]+)$/i;
const NON_AID_ID_CLASSES = new Set(['peek', 'inline', 'inline-full', 'inline-bare']);
const proseAdaptiveRubyState = new WeakMap();
const proseAdaptiveGlossState = new WeakMap();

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

function setAttrIfChanged(el, name, value) {
  if (typeof el?.setAttribute !== 'function') return;
  if (typeof el.getAttribute === 'function' && el.getAttribute(name) === value) return;
  el.setAttribute(name, value);
}

function removeAttrIfPresent(el, name) {
  if (typeof el?.removeAttribute !== 'function') return;
  if (typeof el.hasAttribute === 'function' && !el.hasAttribute(name)) return;
  if (typeof el.hasAttribute !== 'function' && typeof el.getAttribute === 'function' && el.getAttribute(name) === null) {
    return;
  }
  el.removeAttribute(name);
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
  return '';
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
    const kind = rubyAidKindOf(rubyEl);
    const adaptive = Boolean(kind && adaptiveKinds.has(kind));
    if (adaptive) {
      const baseText = rubyBaseTextOf(rubyEl);
      const expanded = String(Boolean(rubyEl.classList?.contains?.('aid-peek')));
      const label = baseText ? `Toggle ${kind} reading for ${baseText}` : `Toggle ${kind} reading`;
      setAttrIfChanged(rubyEl, 'tabindex', '0');
      setAttrIfChanged(rubyEl, 'role', 'button');
      setAttrIfChanged(rubyEl, 'aria-expanded', expanded);
      setAttrIfChanged(rubyEl, 'aria-label', label);
    } else {
      removeAttrIfPresent(rubyEl, 'tabindex');
      removeAttrIfPresent(rubyEl, 'role');
      removeAttrIfPresent(rubyEl, 'aria-expanded');
      removeAttrIfPresent(rubyEl, 'aria-label');
      if (rubyEl.classList?.contains?.('aid-peek')) {
        rubyEl.classList.remove('aid-peek');
      }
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

export function syncShellPrefs({
  theme,
  size,
  readingMode,
  glossMode,
  readingAids = [],
  getReadingAidMode = () => 'off',
}) {
  if (typeof document === 'undefined') return;

  const prevAdaptiveGloss = isAdaptiveGlossActive(document.body.classList);
  applyThemeToDocument(theme);
  document.documentElement.style.setProperty('--reader-size', `${size}px`);
  document.body.classList.toggle('reading-mode-fade', readingMode === 'fade');
  document.body.classList.toggle('reading-mode-target', readingMode === 'target');
  document.body.classList.toggle('gloss-adaptive', glossMode === 'adaptive');
  document.body.classList.toggle('gloss-all', glossMode === 'all');
  document.body.classList.toggle('hide-gloss', glossMode === 'off');

  syncToggleGroup($$('.theme-switch button'), (b) => b.dataset.themeSet === theme);
  syncToggleGroup($$('#seg-reading-mode [data-reading-mode]'), (btn) => btn.dataset.readingMode === readingMode);

  const glossSeg = $('#seg-gloss-mode');
  const glossDisabled = readingMode === 'target';
  if (glossSeg) {
    glossSeg.classList.toggle('is-disabled', glossDisabled);
    glossSeg.setAttribute('aria-disabled', String(glossDisabled));
  }
  const glossBtns = $$('#seg-gloss-mode [data-gloss-mode]');
  syncToggleGroup(glossBtns, (btn) => btn.dataset.glossMode === glossMode);
  glossBtns.forEach((btn) => {
    btn.disabled = glossDisabled;
  });

  // Reading aids (capability-driven per language)
  const prevAdaptiveKey = currentAdaptiveRubyKey(document.body.classList);
  const classesToRemove = new Set(['has-ruby-active', 'aid-ipa-on']);
  if (typeof document.body.classList[Symbol.iterator] === 'function') {
    for (const cls of document.body.classList) {
      if (AID_MODE_CLASS_RE.test(String(cls || ''))) classesToRemove.add(cls);
    }
  }
  for (const aidId of registeredReadingAidIds()) {
    classesToRemove.add(`aid-${aidId}-adaptive`);
    classesToRemove.add(`aid-${aidId}-all`);
    classesToRemove.add(`aid-${aidId}-off`);
  }
  for (const aid of readingAids) {
    const aidId = String(aid?.id || '').trim().toLowerCase();
    if (!aidId) continue;
    classesToRemove.add(`aid-${aidId}-adaptive`);
    classesToRemove.add(`aid-${aidId}-all`);
    classesToRemove.add(`aid-${aidId}-off`);
    classesToRemove.add(`aid-${aidId}-on`);
  }
  document.body.classList.remove(...classesToRemove);

  const activeDataAidAttrs = new Set();
  if (document.body.attributes && typeof document.body.attributes[Symbol.iterator] === 'function') {
    for (const attr of [...document.body.attributes]) {
      if (attr?.name?.startsWith('data-aid-')) {
        activeDataAidAttrs.add(attr.name);
      }
    }
  }

  let rubyActive = false;
  for (const aid of readingAids) {
    const mode = getReadingAidMode(aid);
    const aidId = String(aid?.id || '').trim().toLowerCase();
    const aidKind = String(aid?.kind || 'ruby').trim().toLowerCase();
    if (aidId) {
      const dataAttr = `data-aid-${aidId}`;
      activeDataAidAttrs.delete(dataAttr);
      setAttrIfChanged(document.body, dataAttr, mode);
      if (aidKind === 'phonetic') {
        document.body.classList.toggle(`aid-${aidId}-on`, mode === 'on');
      } else if (aidKind === 'ruby' || aidKind === 'inline') {
        document.body.classList.add(`aid-${aidId}-${mode}`);
        if (aidKind === 'ruby' && mode !== 'off') rubyActive = true;
      }
    }
    const segBtns = $$(`#reader-aids [data-aid-id="${aid.id}"][data-aid-lang="${aid.lang}"][data-aid-mode]`);
    if (segBtns.length) {
      syncToggleGroup(segBtns, (btn) => btn.dataset.aidMode === mode);
    }
    const toggleBtn = $(`#reader-aids [data-aid-toggle="${aid.id}"][data-aid-lang="${aid.lang}"]`);
    if (toggleBtn) {
      const on = mode === 'on';
      toggleBtn.classList.toggle('active', on);
      toggleBtn.setAttribute('aria-pressed', String(on));
    }
  }
  for (const staleAttr of activeDataAidAttrs) {
    removeAttrIfPresent(document.body, staleAttr);
  }
  document.body.classList.toggle('has-ruby-active', rubyActive);
  const nextAdaptiveKey = currentAdaptiveRubyKey(document.body.classList);
  const nextAdaptiveGloss = isAdaptiveGlossActive(document.body.classList);
  const nextAdaptiveGlossKey = nextAdaptiveGloss ? '1' : '0';
  const prose = $('#prose');
  if (prevAdaptiveKey !== nextAdaptiveKey || (prose && getRecordedAdaptiveRubyKey(prose) !== nextAdaptiveKey)) {
    syncAdaptiveRubyTriggers();
  }
  if (prevAdaptiveGloss !== nextAdaptiveGloss || (prose && getRecordedAdaptiveGlossState(prose) !== nextAdaptiveGlossKey)) {
    syncAdaptiveGlossTriggers();
  }
}

export function syncDuePill(status) {
  if (typeof document === 'undefined' || !status) return;
  const due = Number(status.due || 0);
  const newReady = Number(status.new_ready || 0);
  const reviewable = due + newReady;

  const pill = $('#due-pill');
  if (pill) {
    pill.hidden = !reviewable;
    pill.textContent = reviewable;
    if (due && newReady) {
      pill.title = `${due} due, ${newReady} new`;
    } else if (newReady) {
      pill.title = `${newReady} new ready to review`;
    } else if (due) {
      pill.title = `${due} due for review`;
    } else {
      pill.title = '';
    }
  }

  const subDue = $('#sub-tab-due-count');
  if (subDue) {
    subDue.hidden = !reviewable;
    subDue.textContent = reviewable;
  }
}

export function syncActiveTab(name) {
  if (typeof document === 'undefined') return;
  $$('.tabs a').forEach((a) => {
    const active = a.dataset.tab === name;
    a.classList.toggle('active', active);
    if (active) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
}

function setButtonLabel(id, text, title) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  el.title = title;
}

function syncModeButtonLabels(bName, tName) {
  setButtonLabel('btn-mode-fade', `Fade ${bName}`, `Fade ${bName} so ${tName} stands out (F)`);
  setButtonLabel('btn-mode-target', `${tName} only`, `Hide ${bName} and read only ${tName} (E)`);
  setButtonLabel('player-target-only', `${tName} only`, `Read only ${tName} phrases aloud`);
}

function addProfileIfMissing(profileMap, prof) {
  if (prof?.code && !profileMap.has(prof.code)) {
    profileMap.set(prof.code, prof);
  }
}

function collectShellProfiles(availableProfiles, availablePairs, activePair) {
  const profileMap = new Map();
  for (const prof of availableProfiles) {
    if (prof && prof.code) profileMap.set(prof.code, prof);
  }
  for (const pair of availablePairs) {
    addProfileIfMissing(profileMap, pair?.base);
    addProfileIfMissing(profileMap, pair?.target);
  }
  addProfileIfMissing(profileMap, activePair?.base);
  addProfileIfMissing(profileMap, activePair?.target);
  return [...profileMap.values()];
}

function syncProfileSelects(availableProfiles, availablePairs, activePair) {
  const baseSelect = document.getElementById('pair-base');
  const targetSelect = document.getElementById('pair-target');
  if (!baseSelect || !targetSelect) return;

  const profiles = collectShellProfiles(availableProfiles, availablePairs, activePair);
  const desired = profiles.map((p) => `${p.code}:${p.name}`).join('|');
  if (baseSelect.dataset.profiles !== desired) {
    const optionsHtml = profiles
      .map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.name)}</option>`)
      .join('');
    baseSelect.innerHTML = optionsHtml;
    targetSelect.innerHTML = optionsHtml;
    baseSelect.dataset.profiles = desired;
    targetSelect.dataset.profiles = desired;
  }
  baseSelect.value = baseCode();
  targetSelect.value = targetCode();
  baseSelect.dataset.current = baseCode();
  targetSelect.dataset.current = targetCode();
}

function renderPairSwitcherOptions(pairs) {
  const groups = new Map();
  for (const pair of pairs) {
    if (!pair?.id) continue;
    const baseKey = String(pair.base?.code || '').toLowerCase() || pair.id;
    const baseLabel = pair.base?.name ? String(pair.base.name).trim() : baseKey.toUpperCase();
    if (!groups.has(baseKey)) groups.set(baseKey, { label: baseLabel, items: [] });
    groups.get(baseKey).items.push(pair);
  }
  const renderOpt = (p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(pairLabel(p))}</option>`;
  if (groups.size <= 1) {
    return pairs.map(renderOpt).join('');
  }
  return [...groups.values()]
    .map((group) => `<optgroup label="From ${escapeHtml(group.label)}">${group.items.map(renderOpt).join('')}</optgroup>`)
    .join('');
}

function syncPairSwitcher(supportedPairs, activePair) {
  const switcher = document.getElementById('pair-switcher');
  if (!switcher) return;

  const pairs = supportedPairs.length ? [...supportedPairs] : [activePair];
  if (activePair?.id && !pairs.some((p) => p && p.id === activePair.id)) {
    pairs.push(activePair);
  }
  const desired = pairs.map((p) => `${p.id}:${pairLabel(p)}`).join('|');
  if (switcher.dataset.pairs !== desired) {
    switcher.innerHTML = renderPairSwitcherOptions(pairs);
    switcher.dataset.pairs = desired;
  }
  switcher.value = activePair.id;
}

export function syncLanguageLabels() {
  if (typeof document === 'undefined') return;
  const activePair = getLanguagePair();
  const readerPair = getEffectiveReadingAidPair() || activePair;
  const availablePairs = getAvailablePairs();
  const supportedPairs = getAllSupportedPairs();
  const availableProfiles = getAvailableProfiles();

  if (document.documentElement) {
    document.documentElement.lang = 'en';
  }
  const tName = targetName(readerPair);
  const bName = baseName(readerPair);
  if (!document.title || document.title === 'Diglota' || document.title.startsWith('Diglota:')) {
    document.title = `Diglota: ${pairLabel(activePair)}`;
  }

  syncModeButtonLabels(bName, tName);
  syncProfileSelects(availableProfiles, availablePairs, activePair);
  syncPairSwitcher(supportedPairs, activePair);
}

registerShellHooks({
  syncActiveTab,
  syncDuePill,
  syncLanguageLabels,
  syncShellPrefs,
});
