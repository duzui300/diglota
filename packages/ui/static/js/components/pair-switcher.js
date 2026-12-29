/**
 * Shared language-pair switcher component for collecting language profiles,
 * rendering/syncing base/target <select> controls, and coordinating
 * focus-preserving pair switches across the app shell and import modal.
 */

import { escapeHtml } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import {
  baseCode,
  getAllSupportedPairs,
  getAvailablePairs,
  getAvailableProfiles,
  getLanguagePair,
  targetCode,
} from '../lib/language.js';
import { switchLanguagePair } from '../lib/state.js';

export function collectLanguageProfiles({
  availableProfiles = getAvailableProfiles(),
  availablePairs = getAvailablePairs(),
  supportedPairs = getAllSupportedPairs(),
  activePair = getLanguagePair(),
} = {}) {
  const profileMap = new Map();
  const addProfileIfMissing = (prof) => {
    if (prof?.code && !profileMap.has(prof.code)) {
      profileMap.set(prof.code, prof);
    }
  };
  for (const prof of availableProfiles || []) {
    if (prof?.code) profileMap.set(prof.code, prof);
  }
  for (const pair of availablePairs || []) {
    addProfileIfMissing(pair?.base);
    addProfileIfMissing(pair?.target);
  }
  for (const pair of supportedPairs || []) {
    addProfileIfMissing(pair?.base);
    addProfileIfMissing(pair?.target);
  }
  addProfileIfMissing(activePair?.base);
  addProfileIfMissing(activePair?.target);
  return [...profileMap.values()];
}

export function renderProfileOptionsHtml(profiles, selectedCode = null) {
  return (profiles || [])
    .map((p) => {
      const selectedAttr = selectedCode !== null && p.code === selectedCode ? ' selected' : '';
      return `<option value="${escapeHtml(p.code)}"${selectedAttr}>${escapeHtml(p.name)}</option>`;
    })
    .join('');
}

export function syncProfileSelectElements({
  baseSelect,
  targetSelect,
  availableProfiles = getAvailableProfiles(),
  availablePairs = getAvailablePairs(),
  supportedPairs = getAllSupportedPairs(),
  activePair = getLanguagePair(),
  activeBase = baseCode(),
  activeTarget = targetCode(),
} = {}) {
  if (!baseSelect || !targetSelect) return;

  const profiles = collectLanguageProfiles({
    availableProfiles,
    availablePairs,
    supportedPairs,
    activePair,
  });
  const desired = profiles.map((p) => `${p.code}:${p.name}`).join('|');
  if (baseSelect.dataset?.profiles !== desired || targetSelect.dataset?.profiles !== desired) {
    const optionsHtml = renderProfileOptionsHtml(profiles);
    baseSelect.innerHTML = optionsHtml;
    targetSelect.innerHTML = optionsHtml;
    if (baseSelect.dataset) baseSelect.dataset.profiles = desired;
    if (targetSelect.dataset) targetSelect.dataset.profiles = desired;
  }
  baseSelect.value = activeBase;
  targetSelect.value = activeTarget;
  if (baseSelect.dataset) baseSelect.dataset.current = activeBase;
  if (targetSelect.dataset) targetSelect.dataset.current = activeTarget;
}

export function bindPairSwitcher({
  baseSelect = null,
  targetSelect = null,
  swapButton = null,
  switchPair = switchLanguagePair,
  optimisticUpdate = true,
  onBeforeSwitch = null,
  onAfterSwitch = null,
  onError = null,
  onFinally = null,
} = {}) {
  const controls = [baseSelect, targetSelect, swapButton].filter(Boolean);
  let inFlightPairValues = null;

  const isBusy = () => controls.some((el) => isAriaDisabled(el));

  const syncToActive = () => {
    const curBase = baseCode();
    const curTarget = targetCode();
    if (baseSelect) {
      baseSelect.value = curBase;
      if (baseSelect.dataset) baseSelect.dataset.current = curBase;
    }
    if (targetSelect) {
      targetSelect.value = curTarget;
      if (targetSelect.dataset) targetSelect.dataset.current = curTarget;
    }
  };

  const switchTo = async (nextPairId, meta = {}) => {
    if (!nextPairId || isBusy()) return false;
    const [parsedBase, parsedTarget] = String(nextPairId).split('-');
    if (optimisticUpdate) {
      if (baseSelect && parsedBase) baseSelect.value = parsedBase;
      if (targetSelect && parsedTarget) targetSelect.value = parsedTarget;
    }
    inFlightPairValues = {
      base: baseSelect?.value ?? parsedBase ?? null,
      target: targetSelect?.value ?? parsedTarget ?? null,
    };
    controls.forEach((el) => setAriaDisabled(el, true, { busy: true }));
    let succeeded = false;
    try {
      if (typeof onBeforeSwitch === 'function') {
        const beforeResult = onBeforeSwitch(nextPairId, meta);
        if (beforeResult && typeof beforeResult.then === 'function') {
          await beforeResult;
        }
      }
      await switchPair(nextPairId);
      syncToActive();
      if (typeof onAfterSwitch === 'function') {
        await onAfterSwitch(nextPairId, meta);
      }
      succeeded = true;
      return true;
    } catch (err) {
      syncToActive();
      if (typeof onError === 'function') {
        await onError(err, nextPairId, meta);
      }
      return false;
    } finally {
      inFlightPairValues = null;
      controls.forEach((el) => setAriaDisabled(el, false, { busy: false }));
      if (typeof onFinally === 'function') {
        await onFinally({ nextPairId, meta, succeeded });
      }
    }
  };

  if (baseSelect && targetSelect) {
    baseSelect.addEventListener('change', () => {
      if (isBusy()) {
        baseSelect.value = inFlightPairValues?.base ?? baseSelect.dataset?.current ?? baseCode();
        return;
      }
      const prevBase = baseSelect.dataset?.current || baseCode();
      const nextBase = baseSelect.value;
      let nextTarget = targetSelect.value;
      if (nextBase === nextTarget) {
        nextTarget = prevBase;
        targetSelect.value = nextTarget;
      }
      if (nextBase && nextTarget && nextBase !== nextTarget) {
        switchTo(`${nextBase}-${nextTarget}`, { source: 'base' });
      }
    });

    targetSelect.addEventListener('change', () => {
      if (isBusy()) {
        targetSelect.value = inFlightPairValues?.target ?? targetSelect.dataset?.current ?? targetCode();
        return;
      }
      const prevTarget = targetSelect.dataset?.current || targetCode();
      const nextTarget = targetSelect.value;
      let nextBase = baseSelect.value;
      if (nextTarget === nextBase) {
        nextBase = prevTarget;
        baseSelect.value = nextBase;
      }
      if (nextBase && nextTarget && nextBase !== nextTarget) {
        switchTo(`${nextBase}-${nextTarget}`, { source: 'target' });
      }
    });
  }

  if (swapButton) {
    swapButton.addEventListener('click', () => {
      if (isBusy()) return;
      const curBase = baseSelect ? baseSelect.value : baseCode();
      const curTarget = targetSelect ? targetSelect.value : targetCode();
      if (curBase && curTarget && curBase !== curTarget) {
        switchTo(`${curTarget}-${curBase}`, { source: 'swap' });
      }
    });
  }

  return { switchTo, syncToActive };
}
