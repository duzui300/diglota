/**
 * App-shell DOM synchronization for top-bar controls, reading-mode body
 * classes, due-pill counters, and active language-pair labels.
 */

import { $, $$, escapeHtml, extractPlainText, syncToggleGroup } from '../lib/dom.js';
import { registerShellHooks } from '../lib/state.js';
import { applyThemeToDocument } from '../lib/theme.js';
import {
  baseCode,
  baseName,
  getAvailablePairs,
  getAvailableProfiles,
  getLanguagePair,
  pairLabel,
  targetCode,
  targetName,
} from '../lib/language.js';

export function clearReadingModeClasses() {
  if (typeof document === 'undefined' || !document.body?.classList) return;
  document.body.classList.remove('reading-mode-fade', 'reading-mode-target');
}

const RUBY_AID_KINDS = ['furigana', 'pinyin', 'hanja'];

function rubyAidKindOf(rubyEl) {
  const fromData = rubyEl?.dataset?.aidKind;
  if (fromData) return fromData;
  for (const kind of RUBY_AID_KINDS) {
    if (rubyEl?.classList?.contains(`aid-${kind}`)) return kind;
  }
  return '';
}

export function syncAdaptiveRubyTriggers(root = typeof document !== 'undefined' ? document : null) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  const bodyClasses = typeof document !== 'undefined' ? document.body?.classList : null;
  const adaptiveKinds = new Set(
    RUBY_AID_KINDS.filter((kind) => Boolean(bodyClasses?.contains?.(`aid-${kind}-adaptive`))),
  );
  root.querySelectorAll('#prose .en ruby').forEach((rubyEl) => {
    const kind = rubyAidKindOf(rubyEl);
    const adaptive = Boolean(kind && adaptiveKinds.has(kind));
    if (adaptive) {
      const baseText = String(rubyEl.dataset?.aidBase || extractPlainText(rubyEl) || '').trim();
      rubyEl.setAttribute?.('tabindex', '0');
      rubyEl.setAttribute?.('role', 'button');
      rubyEl.setAttribute?.('aria-expanded', String(Boolean(rubyEl.classList?.contains?.('aid-peek'))));
      rubyEl.setAttribute?.(
        'aria-label',
        baseText ? `Toggle ${kind} reading for ${baseText}` : `Toggle ${kind} reading`,
      );
    } else {
      rubyEl.removeAttribute?.('tabindex');
      rubyEl.removeAttribute?.('role');
      rubyEl.removeAttribute?.('aria-expanded');
      rubyEl.removeAttribute?.('aria-label');
      rubyEl.classList?.remove?.('aid-peek');
    }
  });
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
  document.body.classList.remove(
    'aid-furigana-adaptive', 'aid-furigana-all', 'aid-furigana-off',
    'aid-pinyin-adaptive', 'aid-pinyin-all', 'aid-pinyin-off',
    'aid-hanja-adaptive', 'aid-hanja-all', 'aid-hanja-off',
    'aid-ipa-on', 'has-ruby-active',
  );
  let rubyActive = false;
  for (const aid of readingAids) {
    const mode = getReadingAidMode(aid);
    if (aid.id === 'furigana') {
      document.body.classList.add(`aid-furigana-${mode}`);
      if (mode !== 'off') rubyActive = true;
    } else if (aid.id === 'pinyin') {
      document.body.classList.add(`aid-pinyin-${mode}`);
      if (mode !== 'off') rubyActive = true;
    } else if (aid.id === 'hanja') {
      document.body.classList.add(`aid-hanja-${mode}`);
      if (mode !== 'off') rubyActive = true;
    } else if (aid.id === 'ipa') {
      document.body.classList.toggle('aid-ipa-on', mode === 'on');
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
  document.body.classList.toggle('has-ruby-active', rubyActive);
  syncAdaptiveRubyTriggers();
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

export function syncLanguageLabels() {
  if (typeof document === 'undefined') return;
  const activePair = getLanguagePair();
  const availablePairs = getAvailablePairs();
  const availableProfiles = getAvailableProfiles();

  if (document.documentElement) {
    document.documentElement.lang = 'en';
  }
  const tName = targetName();
  const bName = baseName();
  if (!document.title || document.title === 'Diglota' || document.title.startsWith('Diglota:')) {
    document.title = `Diglota: ${pairLabel(activePair)}`;
  }

  const btnFade = document.getElementById('btn-mode-fade');
  if (btnFade) {
    btnFade.textContent = `Fade ${bName}`;
    btnFade.title = `Fade ${bName} so ${tName} stands out (F)`;
  }
  const btnTarget = document.getElementById('btn-mode-target');
  if (btnTarget) {
    btnTarget.textContent = `${tName} only`;
    btnTarget.title = `Hide ${bName} and read only ${tName} (E)`;
  }
  const playerTargetOnly = document.getElementById('player-target-only');
  if (playerTargetOnly) {
    playerTargetOnly.textContent = `${tName} only`;
    playerTargetOnly.title = `Read only ${tName} phrases aloud`;
  }

  const baseSelect = document.getElementById('pair-base');
  const targetSelect = document.getElementById('pair-target');
  if (baseSelect && targetSelect) {
    const profileMap = new Map();
    for (const prof of availableProfiles) {
      if (prof && prof.code) profileMap.set(prof.code, prof);
    }
    for (const pair of availablePairs) {
      if (pair?.base?.code && !profileMap.has(pair.base.code)) profileMap.set(pair.base.code, pair.base);
      if (pair?.target?.code && !profileMap.has(pair.target.code)) profileMap.set(pair.target.code, pair.target);
    }
    if (activePair?.base?.code && !profileMap.has(activePair.base.code)) {
      profileMap.set(activePair.base.code, activePair.base);
    }
    if (activePair?.target?.code && !profileMap.has(activePair.target.code)) {
      profileMap.set(activePair.target.code, activePair.target);
    }
    const profiles = [...profileMap.values()];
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

  const switcher = document.getElementById('pair-switcher');
  if (switcher) {
    const pairs = availablePairs.length ? [...availablePairs] : [activePair];
    if (activePair?.id && !pairs.some((p) => p && p.id === activePair.id)) {
      pairs.push(activePair);
    }
    const desired = pairs.map((p) => `${p.id}:${pairLabel(p)}`).join('|');
    if (switcher.dataset.pairs !== desired) {
      switcher.innerHTML = pairs
        .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(pairLabel(p))}</option>`)
        .join('');
      switcher.dataset.pairs = desired;
    }
    switcher.value = activePair.id;
  }
}

registerShellHooks({
  syncActiveTab,
  syncDuePill,
  syncLanguageLabels,
  syncShellPrefs,
});
