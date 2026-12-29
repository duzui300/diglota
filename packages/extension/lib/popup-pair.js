/**
 * Popup language-pair controller: dual base/target picker rendering,
 * mismatch banner recovery, and consolidated pair switching.
 */

import { $, escapeHtml } from '../vendor/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../vendor/busy-action.js';
import { logWarn } from '../vendor/diag.js';
import { primaryLangSubtag } from '../vendor/text-utils.js';
import { isFocusWithin } from './contracts.js';
import { ensurePopupStore, POPUP_EVENTS } from './popup-store.js';
import { ensurePopupFeedback } from './popup-feedback.js';
import {
  buildPairOptionsHtml,
  collectAvailableProfiles,
  mergePairSwitchStatus,
  reconcilePairChoice,
  resolveActiveCodes,
  resolveMismatchPairForStatus,
  resolveSelectChangePair,
} from './popup-pair-helpers.js';

export { collectAvailableProfiles, resolveActiveCodes };

function buildMismatchMarkup(detectedLang, baseName, matchingPair) {
  const switchBtn = matchingPair
    ? `<div class="lang-mismatch-actions"><button type="button" class="btn sm" data-switch-pair="${escapeHtml(matchingPair.id)}">Switch to ${escapeHtml(matchingPair.label || matchingPair.id)}</button></div>`
    : '';
  return `<div>Detected source language <strong>${escapeHtml(detectedLang)}</strong>, but active pair expects <strong>${escapeHtml(baseName)}</strong>. You can still weave as-is.</div>${switchBtn}`;
}

function syncSelectOptions(baseSelect, targetSelect, profiles) {
  const { desired, html } = buildPairOptionsHtml(profiles);
  const needsUpdate = baseSelect.dataset?.profiles !== desired || targetSelect.dataset?.profiles !== desired;
  if (!needsUpdate) return;
  baseSelect.innerHTML = html;
  targetSelect.innerHTML = html;
  if (baseSelect.dataset) baseSelect.dataset.profiles = desired;
  if (targetSelect.dataset) targetSelect.dataset.profiles = desired;
}

function applySelectCodes(selectEl, code) {
  if (code) selectEl.value = code;
  if (selectEl.dataset) selectEl.dataset.current = code;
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
  onDuplicateCleared = null,
} = {}) {
  const store = ensurePopupStore(rawStore, state);
  const feedback = ensurePopupFeedback(rawFeedback, { doc, store, announceOnce });
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  let inFlightPairValues = null;

  function getPairControls() {
    const baseSelect = query('#clip-pair-base');
    const targetSelect = query('#clip-pair-target');
    const swapBtn = query('#clip-pair-swap');
    return {
      baseSelect,
      targetSelect,
      swapBtn,
      list: [baseSelect, targetSelect, swapBtn].filter(Boolean),
    };
  }

  function arePairControlsBusy(controls) {
    return controls.some((ctrl) => isAriaDisabled(ctrl));
  }

  function setPairControlsBusy(controls, busy) {
    for (const ctrl of controls) {
      setAriaDisabled(ctrl, busy, { busy });
    }
  }

  function resolveMismatchTargetPair(detectedLang) {
    return resolveMismatchPairForStatus(store.getStatus(), detectedLang);
  }

  function clearLangMismatch(box) {
    box.hidden = true;
    box.innerHTML = '';
    feedback.clearAnnouncement('lang-mismatch');
  }

  function shouldShowMismatch(detected, baseCode) {
    return Boolean(detected && baseCode && detected !== baseCode && store.getMode() !== 'edit');
  }

  function renderLangMismatch(inspect) {
    const box = query('#clip-lang-mismatch');
    if (!box) return;
    const status = store.getStatus();
    const detected = primaryLangSubtag(inspect?.lang);
    const { activeBase: baseCode } = resolveActiveCodes(status);
    if (!shouldShowMismatch(detected, baseCode)) {
      clearLangMismatch(box);
      return;
    }

    const baseName = status?.language?.base?.name || baseCode.toUpperCase();
    const matchingPair = resolveMismatchTargetPair(inspect?.lang);
    box.innerHTML = buildMismatchMarkup(inspect.lang, baseName, matchingPair);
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
    syncSelectOptions(baseSelect, targetSelect, profiles);
    applySelectCodes(baseSelect, activeBase);
    applySelectCodes(targetSelect, activeTarget);
    row.hidden = false;
  }

  function revertBusySelect(isBase, primaryEl, activeBase, activeTarget) {
    const inFlightCode = isBase ? inFlightPairValues?.base : inFlightPairValues?.target;
    const fallbackCode = isBase ? activeBase : activeTarget;
    const revertCode = inFlightCode ?? primaryEl.dataset?.current ?? fallbackCode;
    if (revertCode) primaryEl.value = revertCode;
  }

  function handleSelectChange(role) {
    const baseSelect = query('#clip-pair-base');
    const targetSelect = query('#clip-pair-target');
    if (!baseSelect || !targetSelect) return Promise.resolve();

    const isBase = role === 'base';
    const primaryEl = isBase ? baseSelect : targetSelect;
    const otherEl = isBase ? targetSelect : baseSelect;
    const { activeBase, activeTarget } = resolveActiveCodes(store.getStatus());

    if (arePairControlsBusy([baseSelect, targetSelect])) {
      revertBusySelect(isBase, primaryEl, activeBase, activeTarget);
      return Promise.resolve();
    }

    const { pairId, swapOtherTo } = resolveSelectChangePair({
      role,
      primaryValue: primaryEl.value,
      otherValue: otherEl.value,
      primaryCurrent: primaryEl.dataset?.current,
      activeBase,
      activeTarget,
    });
    if (swapOtherTo) otherEl.value = swapOtherTo;
    return pairId ? handlePairChange(pairId, { source: role }) : Promise.resolve();
  }

  function handleBaseChange() {
    return handleSelectChange('base');
  }

  function handleTargetChange() {
    return handleSelectChange('target');
  }

  function handleSwapPair() {
    const { baseSelect, targetSelect, list } = getPairControls();
    if (arePairControlsBusy(list)) return Promise.resolve();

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
      );
    }
  }

  async function refreshStatusAfterSwitch(api, res) {
    const merged = mergePairSwitchStatus(store.getStatus(), res);
    store.setStatus(merged || await api('/api/status'));
  }

  async function refreshOptionsAfterSwitch(api, res) {
    if (res && res.options) {
      store.setOptions(res.options);
      return;
    }
    const freshOptions = await api('/api/import/options').catch((err) => {
      logWarn('popup', 'Failed to refresh import options after pair switch', err);
      return null;
    });
    if (freshOptions) store.setOptions(freshOptions);
  }

  async function commitPairSwitch(pairId) {
    const api = store.getApi();
    const choice = store.getChoice();
    const res = await api('/api/import/pair', {
      method: 'POST',
      body: {
        active_pair: pairId,
        level: choice.level ?? null,
        ratio: choice.ratio ?? null,
        weave: choice.weave ?? null,
      },
    });

    await refreshStatusAfterSwitch(api, res);
    await refreshOptionsAfterSwitch(api, res);
    const choiceReconciled = reconcilePairChoice(store, sendBg);
    return { initialPreview: choiceReconciled ? null : (res?.preview || null) };
  }

  function showPairError(err) {
    feedback.showSubmitError(err?.message || 'Could not switch language pair.');
    renderPairSelector();
  }

  function clearStaleDuplicateNotice() {
    store.clearInspectDuplicate();
    store.emit(POPUP_EVENTS.DUPLICATE_CLEARED);
    if (typeof onDuplicateCleared === 'function') {
      onDuplicateCleared();
    }
  }

  function notifyStatusRefreshed(payload) {
    store.emit(POPUP_EVENTS.STATUS_REFRESHED, payload);
    if (typeof onStatusRefreshed === 'function') {
      onStatusRefreshed(payload);
    }
  }

  function notifyInspectNeeded(inspectOpts) {
    store.emit(POPUP_EVENTS.INSPECT_NEEDED, inspectOpts);
    if (typeof onInspectNeeded === 'function') {
      onInspectNeeded(inspectOpts);
    }
  }

  async function executePairSwitch(pairId) {
    const { initialPreview } = await commitPairSwitch(pairId);
    renderPairSelector();
    notifyStatusRefreshed({ initialPreview });

    if (store.getMode() === 'edit') {
      renderLangMismatch(null);
      return false;
    }
    clearStaleDuplicateNotice();
    return true;
  }

  function beginPairSwitch(controls) {
    feedback.clearSubmitError();
    inFlightPairValues = {
      base: controls.baseSelect?.value ?? null,
      target: controls.targetSelect?.value ?? null,
    };
    setPairControlsBusy(controls.list, true);
  }

  function finalizePairSwitch(controls, shouldInspect, focusIntent) {
    inFlightPairValues = null;
    setPairControlsBusy(controls.list, false);
    if (!(shouldInspect && focusIntent.shouldRestoreMismatch)) {
      restoreFocusIntent(focusIntent);
    }
  }

  async function handlePairChange(pairId, { source = 'base' } = {}) {
    if (!store.getApi() || !pairId) return;
    const controls = getPairControls();
    if (arePairControlsBusy(controls.list)) return;

    const focusIntent = captureFocusIntent(source, controls);
    beginPairSwitch(controls);

    let shouldInspect = false;
    try {
      shouldInspect = await executePairSwitch(pairId);
    } catch (err) {
      showPairError(err);
    } finally {
      finalizePairSwitch(controls, shouldInspect, focusIntent);
    }

    if (shouldInspect) {
      notifyInspectNeeded(focusIntent.shouldRestoreMismatch ? { restoreFocus: true } : undefined);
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
