/**
 * App-shell DOM synchronization for top-bar controls, reading-mode body
 * classes, due-pill counters, and active language-pair labels.
 */

import { $, $$, escapeHtml, syncToggleGroup } from '../lib/dom.js';
import { getEffectiveReadingAidPair, registerShellHooks } from '../lib/state.js';
import { applyThemeToDocument } from '../lib/theme.js';
import {
  baseCode, baseName, getAllSupportedPairs, getAvailablePairs, getAvailableProfiles,
  getLanguagePair, pairLabel, registeredReadingAidIds, targetCode, targetName,
} from '../lib/language.js';
import {
  currentAdaptiveRubyKey, isAdaptiveGlossActive, removeAttrIfPresent,
  setAttrIfChanged, syncAdaptiveProseTriggers,
} from './adaptive-prose.js';

export function clearReadingModeClasses() {
  if (typeof document === 'undefined' || !document.body?.classList) return;
  document.body.classList.remove('reading-mode-fade', 'reading-mode-target');
}

const AID_MODE_CLASS_RE = /^aid-([a-z0-9_-]+)-(adaptive|all|off|on)$/i;

function syncThemeAndReadingMode(theme, size, readingMode, glossMode) {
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
  glossBtns.forEach((btn) => { btn.disabled = glossDisabled; });
}

function clearStaleReadingAidClasses(readingAids) {
  const classesToRemove = new Set(['has-ruby-active', 'aid-ipa-on']);
  if (typeof document.body.classList[Symbol.iterator] === 'function') {
    for (const cls of document.body.classList) {
      if (AID_MODE_CLASS_RE.test(String(cls || ''))) classesToRemove.add(cls);
    }
  }
  for (const aidId of registeredReadingAidIds()) {
    for (const mode of ['adaptive', 'all', 'off']) classesToRemove.add(`aid-${aidId}-${mode}`);
  }
  for (const aid of readingAids) {
    const aidId = String(aid?.id || '').trim().toLowerCase();
    if (!aidId) continue;
    for (const mode of ['adaptive', 'all', 'off', 'on']) classesToRemove.add(`aid-${aidId}-${mode}`);
  }
  document.body.classList.remove(...classesToRemove);
}

function collectBodyDataAidAttrs() {
  const activeDataAidAttrs = new Set();
  if (document.body.attributes && typeof document.body.attributes[Symbol.iterator] === 'function') {
    for (const attr of [...document.body.attributes]) {
      if (attr?.name?.startsWith('data-aid-')) {
        activeDataAidAttrs.add(attr.name);
      }
    }
  }
  return activeDataAidAttrs;
}

function syncReadingAidControls(aid, mode) {
  const segBtns = $$(`#reader-aids [data-aid-id="${aid.id}"][data-aid-lang="${aid.lang}"][data-aid-mode]`);
  if (segBtns.length) syncToggleGroup(segBtns, (btn) => btn.dataset.aidMode === mode);
  const toggleBtn = $(`#reader-aids [data-aid-toggle="${aid.id}"][data-aid-lang="${aid.lang}"]`);
  if (toggleBtn) {
    toggleBtn.classList.toggle('active', mode === 'on');
    toggleBtn.setAttribute('aria-pressed', String(mode === 'on'));
  }
}

const MODE_PRIORITY = { off: 0, adaptive: 1, all: 2, on: 2 };

function syncReadingAids(readingAids, getReadingAidMode) {
  clearStaleReadingAidClasses(readingAids);
  const activeDataAidAttrs = collectBodyDataAidAttrs();
  let rubyActive = false;
  const roleModes = new Map();
  const trackRole = (attr, mode) => {
    const prev = roleModes.get(attr);
    if (!prev || (MODE_PRIORITY[mode] ?? 0) >= (MODE_PRIORITY[prev] ?? 0)) roleModes.set(attr, mode);
  };
  for (const aid of readingAids) {
    const mode = getReadingAidMode(aid);
    const aidId = String(aid?.id || '').trim().toLowerCase();
    const aidKind = String(aid?.kind || 'ruby').trim().toLowerCase();
    const aidRole = String(aid?.role || 'target').trim().toLowerCase() === 'base' ? 'base' : 'target';
    if (aidId) {
      activeDataAidAttrs.delete(`data-aid-${aidId}`);
      setAttrIfChanged(document.body, `data-aid-${aidId}`, mode);
      if (aidKind === 'phonetic') {
        document.body.classList.toggle(`aid-${aidId}-on`, mode === 'on');
        trackRole('data-aid-phonetic', mode);
      } else if (aidKind === 'ruby' || aidKind === 'inline') {
        document.body.classList.add(`aid-${aidId}-${mode}`);
        if (aidKind === 'ruby' && mode !== 'off') rubyActive = true;
        trackRole(aidKind === 'ruby' ? `data-aid-ruby-${aidRole}` : 'data-aid-inline', mode);
        if (aidKind === 'ruby') {
          $$(`.aid-${aidId}`).forEach((el) => el.classList?.toggle?.('aid-mode-off', mode === 'off'));
        }
      }
    }
    syncReadingAidControls(aid, mode);
  }
  for (const [attr, mode] of roleModes.entries()) {
    activeDataAidAttrs.delete(attr);
    setAttrIfChanged(document.body, attr, mode);
  }
  for (const staleAttr of activeDataAidAttrs) removeAttrIfPresent(document.body, staleAttr);
  document.body.classList.toggle('has-ruby-active', rubyActive);
}

export function syncShellPrefs({
  theme, size, readingMode, glossMode, readingAids = [], getReadingAidMode = () => 'off',
}) {
  if (typeof document === 'undefined') return;
  const prevAdaptiveGloss = isAdaptiveGlossActive(document.body.classList);
  const prevAdaptiveKey = currentAdaptiveRubyKey(document.body.classList);
  syncThemeAndReadingMode(theme, size, readingMode, glossMode);
  syncReadingAids(readingAids, getReadingAidMode);
  syncAdaptiveProseTriggers(prevAdaptiveKey, prevAdaptiveGloss);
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
