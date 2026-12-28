/**
 * Popup language-pair resolution, dual base/target picker rendering,
 * mismatch banner recovery, and consolidated pair switching.
 */

import { $, escapeHtml } from '../vendor/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../vendor/busy-action.js';
import { logWarn } from '../vendor/diag.js';
import { findMatchingLanguagePair, primaryLangSubtag } from '../vendor/text-utils.js';
import { reconcileChoiceLevel } from '../vendor/weave-controls.js';
import { ACTIONS, isFocusWithin } from './contracts.js';
import { ensurePopupStore, POPUP_EVENTS } from './popup-store.js';
import { ensurePopupFeedback } from './popup-feedback.js';

export function collectAvailableProfiles(status) {
  const profileMap = new Map();
  const addProfile = (prof) => {
    const code = primaryLangSubtag(prof?.code);
    if (!code || profileMap.has(code)) return;
    profileMap.set(code, { code, name: prof?.name || code.toUpperCase() });
  };
  if (Array.isArray(status?.profiles)) {
    for (const prof of status.profiles) addProfile(prof);
  }
  if (Array.isArray(status?.languages)) {
    for (const pair of status.languages) {
      addProfile(pair?.base);
      addProfile(pair?.target);
    }
  }
  addProfile(status?.language?.base);
  addProfile(status?.language?.target);
  return [...profileMap.values()];
}

export function resolveActiveCodes(status) {
  let activeBase = primaryLangSubtag(status?.language?.base?.code);
  let activeTarget = primaryLangSubtag(status?.language?.target?.code);
  if (!activeBase || !activeTarget) {
    const rawId = String(status?.active_pair || status?.language_pair || '').trim().toLowerCase();
    const parts = rawId.split('-').filter(Boolean);
    if (parts.length >= 2) {
      if (!activeBase) activeBase = parts[0];
      if (!activeTarget) activeTarget = parts[parts.length - 1];
    }
  }
  return { activeBase, activeTarget };
}

export function createPopupPairController({
  store: rawStore = null,
  feedback: rawFeedback = null,
  state = null,
  doc,
  sendBg = null,
  announceOnce = null,
  moveFocusIfLost = () => false,
  onStatusRefreshed = null,
  onInspectNeeded = null,
} = {}) {
  const store = ensurePopupStore(rawStore, state);
  const feedback = ensurePopupFeedback(rawFeedback, { doc, store, announceOnce });
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  let inFlightPairValues = null;

  function resolveMismatchTargetPair(detectedLang) {
    const status = store.getStatus();
    const detected = primaryLangSubtag(detectedLang);
    const { activeBase, activeTarget } = resolveActiveCodes(status);
    if (!detected || !activeBase || detected === activeBase) return null;

    const pairs = Array.isArray(status?.languages) ? status.languages : [];
    const preferredTarget = activeTarget && activeTarget !== detected ? activeTarget : activeBase;

    if (preferredTarget && preferredTarget !== detected) {
      const exactPair = pairs.find(
        (p) => p
          && primaryLangSubtag(p.base?.code || p.base_code) === detected
          && primaryLangSubtag(p.target?.code || p.target_code) === preferredTarget,
      );
      if (exactPair) return exactPair;

      const profiles = collectAvailableProfiles(status);
      const detectedProfile = profiles.find((p) => p.code === detected);
      const targetProfile = profiles.find((p) => p.code === preferredTarget);
      if (detectedProfile && targetProfile) {
        return {
          id: `${detectedProfile.code}-${targetProfile.code}`,
          label: `${detectedProfile.name} → ${targetProfile.name}`,
          base: detectedProfile,
          target: targetProfile,
        };
      }
    }

    return findMatchingLanguagePair(detectedLang, activeBase, activeTarget, pairs);
  }

  function renderLangMismatch(inspect) {
    const box = query('#clip-lang-mismatch');
    if (!box) return;
    const status = store.getStatus();
    const detected = primaryLangSubtag(inspect?.lang);
    const { activeBase: baseCode } = resolveActiveCodes(status);
    if (!detected || !baseCode || detected === baseCode || store.getMode() === 'edit') {
      box.hidden = true;
      box.innerHTML = '';
      feedback.clearAnnouncement('lang-mismatch');
      return;
    }
    const baseName = status?.language?.base?.name || baseCode.toUpperCase();
    const matchingPair = resolveMismatchTargetPair(inspect?.lang);
    const switchBtn = matchingPair
      ? `<div class="lang-mismatch-actions"><button type="button" class="btn sm" data-switch-pair="${escapeHtml(matchingPair.id)}">Switch to ${escapeHtml(matchingPair.label || matchingPair.id)}</button></div>`
      : '';
    box.innerHTML = `<div>Detected source language <strong>${escapeHtml(inspect.lang)}</strong>, but active pair expects <strong>${escapeHtml(baseName)}</strong>. You can still weave as-is.</div>${switchBtn}`;
    box.hidden = false;
    feedback.announceOnce(
      'lang-mismatch',
      `Detected source language ${inspect.lang}, but active pair expects ${baseName}. You can still weave as-is.`,
      { politeness: 'polite' },
    );
    const btn = query('[data-switch-pair]', box);
    if (btn) {
      btn.addEventListener('click', () => handlePairChange(btn.dataset.switchPair, { source: 'mismatch' }));
    }
  }

  function renderPairSelector() {
    const row = query('#clip-pair-row');
    const baseSelect = query('#clip-pair-base');
    const targetSelect = query('#clip-pair-target');
    if (!row || !baseSelect || !targetSelect) return;
    const status = store.getStatus();
    const profiles = collectAvailableProfiles(status);
    if (profiles.length < 2) {
      row.hidden = true;
      return;
    }
    const { activeBase, activeTarget } = resolveActiveCodes(status);
    const desired = profiles.map((p) => `${p.code}:${p.name}`).join('|');
    if (baseSelect.dataset?.profiles !== desired || targetSelect.dataset?.profiles !== desired) {
      const optionsHtml = profiles
        .map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.name)}</option>`)
        .join('');
      baseSelect.innerHTML = optionsHtml;
      targetSelect.innerHTML = optionsHtml;
      if (baseSelect.dataset) baseSelect.dataset.profiles = desired;
      if (targetSelect.dataset) targetSelect.dataset.profiles = desired;
    }
    if (activeBase) baseSelect.value = activeBase;
    if (activeTarget) targetSelect.value = activeTarget;
    if (baseSelect.dataset) baseSelect.dataset.current = activeBase;
    if (targetSelect.dataset) targetSelect.dataset.current = activeTarget;
    row.hidden = false;
  }

  function handleSelectChange(role) {
    const baseSelect = query('#clip-pair-base');
    const targetSelect = query('#clip-pair-target');
    if (!baseSelect || !targetSelect) return Promise.resolve();

    const isBase = role === 'base';
    const primaryEl = isBase ? baseSelect : targetSelect;
    const otherEl = isBase ? targetSelect : baseSelect;
    const { activeBase, activeTarget } = resolveActiveCodes(store.getStatus());
    if (isAriaDisabled(baseSelect) || isAriaDisabled(targetSelect)) {
      const revertCode = (isBase ? inFlightPairValues?.base : inFlightPairValues?.target)
        ?? primaryEl.dataset?.current
        ?? (isBase ? activeBase : activeTarget);
      if (revertCode) primaryEl.value = revertCode;
      return Promise.resolve();
    }
    const prevPrimary = primaryLangSubtag(primaryEl.dataset?.current || (isBase ? activeBase : activeTarget));
    const nextPrimary = primaryLangSubtag(primaryEl.value);
    let nextOther = primaryLangSubtag(otherEl.value);

    if (nextPrimary && nextPrimary === nextOther && prevPrimary && prevPrimary !== nextPrimary) {
      nextOther = prevPrimary;
      otherEl.value = nextOther;
    }

    const nextBase = isBase ? nextPrimary : nextOther;
    const nextTarget = isBase ? nextOther : nextPrimary;
    if (nextBase && nextTarget && nextBase !== nextTarget) {
      return handlePairChange(`${nextBase}-${nextTarget}`, { source: role });
    }
    return Promise.resolve();
  }

  function handleBaseChange() {
    return handleSelectChange('base');
  }

  function handleTargetChange() {
    return handleSelectChange('target');
  }

  function handleSwapPair() {
    const baseSelect = query('#clip-pair-base');
    const targetSelect = query('#clip-pair-target');
    const swapBtn = query('#clip-pair-swap');
    if (isAriaDisabled(swapBtn) || isAriaDisabled(baseSelect) || isAriaDisabled(targetSelect)) {
      return Promise.resolve();
    }
    const { activeBase, activeTarget } = resolveActiveCodes(store.getStatus());
    const curBase = primaryLangSubtag(baseSelect?.value || activeBase);
    const curTarget = primaryLangSubtag(targetSelect?.value || activeTarget);
    if (curBase && curTarget && curBase !== curTarget) {
      return handlePairChange(`${curTarget}-${curBase}`, { source: 'swap' });
    }
    return Promise.resolve();
  }

  function captureFocusIntent(source, { baseSelect, targetSelect, swapBtn }) {
    const mismatchBox = query('#clip-lang-mismatch');
    const controlMap = { base: baseSelect, target: targetSelect, swap: swapBtn };
    const sourceControl = controlMap[source] || null;
    const activeEl = doc ? doc.activeElement : null;
    return {
      source,
      sourceControl,
      mismatchBox,
      shouldRestoreControl: Boolean(sourceControl && activeEl === sourceControl),
      shouldRestoreMismatch: source === 'mismatch' && isFocusWithin(doc, mismatchBox),
    };
  }

  function restoreFocusIntent(intent) {
    if (intent.shouldRestoreControl) {
      const selectorMap = {
        base: '#clip-pair-base',
        target: '#clip-pair-target',
        swap: '#clip-pair-swap',
      };
      const selector = selectorMap[intent.source] || '#clip-pair-swap';
      moveFocusIfLost(
        intent.sourceControl,
        [() => query(selector), () => query('#clip-title')],
        { force: true },
      );
      return;
    }
    if (intent.shouldRestoreMismatch) {
      moveFocusIfLost(
        intent.mismatchBox,
        [
          () => query('#clip-title'),
          () => query('[data-mode].active', query('#mode-chips')),
          () => query('[data-mode]', query('#mode-chips')),
        ],
        { force: true },
      );
    }
  }

  async function commitPairSwitch(pairId) {
    const api = store.getApi();
    const choice = store.getChoice();
    const pairBody = {
      active_pair: pairId,
      level: choice.level ?? null,
      ratio: choice.ratio ?? null,
      weave: choice.weave ?? null,
    };
    const res = await api('/api/import/pair', {
      method: 'POST',
      body: pairBody,
    });

    if (res && res.active_pair && res.language) {
      const mergedStatus = {
        ...(store.getStatus() || {}),
        active_pair: res.active_pair,
        language: res.language,
      };
      if (typeof res.weave_ready === 'boolean') {
        mergedStatus.weave_ready = res.weave_ready;
      }
      store.setStatus(mergedStatus);
    } else {
      store.setStatus(await api('/api/status'));
    }

    if (res && res.options) {
      store.setOptions(res.options);
    } else {
      const freshOptions = await api('/api/import/options').catch((err) => {
        logWarn('popup', 'Failed to refresh import options after pair switch', err);
        return null;
      });
      if (freshOptions) store.setOptions(freshOptions);
    }

    const nextOptions = store.getOptions();
    let choiceReconciled = false;
    if (nextOptions && Array.isArray(nextOptions.levels) && nextOptions.levels.length > 0) {
      const nextChoice = store.getChoice();
      const { changed } = reconcileChoiceLevel(nextChoice, nextOptions);
      if (changed) {
        store.setChoice(nextChoice);
        choiceReconciled = true;
        if (typeof sendBg === 'function') {
          Promise.resolve(sendBg({ action: ACTIONS.SAVE_CHOICE, choice: { ...nextChoice } })).catch((err) => {
            logWarn('popup', 'Failed to persist weave choice', err);
          });
        }
      }
    }

    return { initialPreview: choiceReconciled ? null : (res?.preview || null) };
  }

  function showPairError(err) {
    feedback.showSubmitError(err?.message || 'Could not switch language pair.');
    renderPairSelector();
  }

  function clearStaleDuplicateNotice() {
    store.clearInspectDuplicate();
    feedback.clearAnnouncement('clip-duplicate');
    const warningsEl = query('#clip-warnings');
    if (!warningsEl) return;
    const dupEl = query('.clip-duplicate-notice', warningsEl);
    if (dupEl && typeof dupEl.remove === 'function') {
      dupEl.remove();
      if (!String(warningsEl.innerHTML || '').trim()) {
        warningsEl.hidden = true;
      }
    } else if (typeof warningsEl.innerHTML === 'string' && warningsEl.innerHTML.includes('clip-duplicate-notice')) {
      warningsEl.innerHTML = warningsEl.innerHTML.replace(
        /<div class="clip-duplicate-notice">[\s\S]*?<\/div>/g,
        '',
      );
      if (!warningsEl.innerHTML.trim()) {
        warningsEl.hidden = true;
      }
    }
  }

  async function handlePairChange(pairId, { source = 'base' } = {}) {
    if (!store.getApi() || !pairId) return;
    const baseSelect = query('#clip-pair-base');
    const targetSelect = query('#clip-pair-target');
    const swapBtn = query('#clip-pair-swap');
    const pairControls = [baseSelect, targetSelect, swapBtn].filter(Boolean);
    if (pairControls.some((ctrl) => isAriaDisabled(ctrl))) return;
    const focusIntent = captureFocusIntent(source, { baseSelect, targetSelect, swapBtn });

    feedback.clearSubmitError();
    inFlightPairValues = {
      base: baseSelect?.value ?? null,
      target: targetSelect?.value ?? null,
    };
    for (const ctrl of pairControls) setAriaDisabled(ctrl, true, { busy: true });
    let shouldInspect = false;
    try {
      const { initialPreview } = await commitPairSwitch(pairId);
      renderPairSelector();
      store.emit(POPUP_EVENTS.STATUS_REFRESHED, { initialPreview });
      if (typeof onStatusRefreshed === 'function') {
        onStatusRefreshed({ initialPreview });
      }

      if (store.getMode() === 'edit') {
        renderLangMismatch(null);
      } else {
        clearStaleDuplicateNotice();
        shouldInspect = true;
      }
    } catch (err) {
      showPairError(err);
    } finally {
      inFlightPairValues = null;
      for (const ctrl of pairControls) setAriaDisabled(ctrl, false, { busy: false });
      if (!(shouldInspect && focusIntent.shouldRestoreMismatch)) {
        restoreFocusIntent(focusIntent);
      }
    }

    if (shouldInspect) {
      const inspectOpts = focusIntent.shouldRestoreMismatch ? { restoreFocus: true } : undefined;
      store.emit(POPUP_EVENTS.INSPECT_NEEDED, inspectOpts);
      if (typeof onInspectNeeded === 'function') {
        onInspectNeeded(inspectOpts);
      }
    }
  }

  return {
    collectAvailableProfiles,
    resolveActiveCodes,
    resolveMismatchTargetPair,
    renderLangMismatch,
    renderPairSelector,
    handleBaseChange,
    handleTargetChange,
    handleSwapPair,
    handlePairChange,
  };
}
