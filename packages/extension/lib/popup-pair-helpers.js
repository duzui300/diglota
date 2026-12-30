/**
 * Pure language-pair resolution, option markup, and status/choice reconciliation
 * helpers for the Diglota browser extension popup.
 */

import { escapeHtml } from '../vendor/dom.js';
import { logWarn } from '../vendor/diag.js';
import { findMatchingLanguagePair, primaryLangSubtag } from '../vendor/text-utils.js';
import { reconcileChoiceLevel } from '../vendor/weave-controls.js';
import { ACTIONS } from './contracts.js';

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

export function resolvePairIdParts(status) {
  const rawId = String(status?.active_pair || status?.language_pair || '').trim().toLowerCase();
  const parts = rawId.split('-').filter(Boolean);
  if (parts.length < 2) return { base: '', target: '' };
  return { base: parts[0], target: parts[parts.length - 1] };
}

export function resolveActiveCodes(status) {
  const fromLangBase = primaryLangSubtag(status?.language?.base?.code);
  const fromLangTarget = primaryLangSubtag(status?.language?.target?.code);
  if (fromLangBase && fromLangTarget) {
    return { activeBase: fromLangBase, activeTarget: fromLangTarget };
  }
  const fallback = resolvePairIdParts(status);
  return {
    activeBase: fromLangBase || fallback.base,
    activeTarget: fromLangTarget || fallback.target,
  };
}

export function isSupportedPairForStatus(status, pairId) {
  const clean = String(pairId || '').trim().toLowerCase();
  const parts = clean.split('-').filter(Boolean);
  if (parts.length !== 2 || parts[0] === parts[1]) return false;
  const [baseCode, targetCode] = parts;
  const pairs = Array.isArray(status?.languages) ? status.languages : [];
  if (pairs.some((pair) => matchesLanguagePair(pair, baseCode, targetCode))) {
    return true;
  }
  const profiles = collectAvailableProfiles(status);
  if (!profiles.length) return false;
  const codes = new Set(profiles.map((p) => p.code));
  return codes.has(baseCode) && codes.has(targetCode);
}

export function matchesLanguagePair(pair, baseCode, targetCode) {
  if (!pair) return false;
  const pairBase = primaryLangSubtag(pair.base?.code || pair.base_code);
  const pairTarget = primaryLangSubtag(pair.target?.code || pair.target_code);
  return pairBase === baseCode && pairTarget === targetCode;
}

export function buildSyntheticPair(profiles, baseCode, targetCode) {
  const baseProfile = profiles.find((p) => p.code === baseCode);
  const targetProfile = profiles.find((p) => p.code === targetCode);
  if (!baseProfile || !targetProfile) return null;
  return {
    id: `${baseProfile.code}-${targetProfile.code}`,
    label: `${baseProfile.name} → ${targetProfile.name}`,
    base: baseProfile,
    target: targetProfile,
  };
}

export function resolveMismatchPairForStatus(status, detectedLang) {
  const detected = primaryLangSubtag(detectedLang);
  const { activeBase, activeTarget } = resolveActiveCodes(status);
  if (!detected || !activeBase || detected === activeBase) return null;

  const pairs = Array.isArray(status?.languages) ? status.languages : [];
  const preferredTarget = activeTarget && activeTarget !== detected ? activeTarget : activeBase;

  if (preferredTarget && preferredTarget !== detected) {
    const exactPair = pairs.find((pair) => matchesLanguagePair(pair, detected, preferredTarget));
    if (exactPair) return exactPair;

    const synthetic = buildSyntheticPair(collectAvailableProfiles(status), detected, preferredTarget);
    if (synthetic) return synthetic;
  }

  return findMatchingLanguagePair(detectedLang, activeBase, activeTarget, pairs);
}

export function buildPairOptionsHtml(profiles) {
  const desired = profiles.map((p) => `${p.code}:${p.name}`).join('|');
  const html = profiles
    .map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.name)}</option>`)
    .join('');
  return { desired, html };
}

export function resolveSelectChangePair({
  role,
  primaryValue,
  otherValue,
  primaryCurrent,
  activeBase,
  activeTarget,
}) {
  const isBase = role === 'base';
  const prevPrimary = primaryLangSubtag(primaryCurrent || (isBase ? activeBase : activeTarget));
  const nextPrimary = primaryLangSubtag(primaryValue);
  let nextOther = primaryLangSubtag(otherValue);
  let swapOtherTo = null;

  if (nextPrimary && nextPrimary === nextOther && prevPrimary && prevPrimary !== nextPrimary) {
    nextOther = prevPrimary;
    swapOtherTo = nextOther;
  }

  const nextBase = isBase ? nextPrimary : nextOther;
  const nextTarget = isBase ? nextOther : nextPrimary;
  const pairId = nextBase && nextTarget && nextBase !== nextTarget ? `${nextBase}-${nextTarget}` : null;
  return { pairId, swapOtherTo };
}

export function mergePairSwitchStatus(currentStatus, res) {
  if (!res || !res.active_pair || !res.language) return null;
  const merged = {
    ...(currentStatus || {}),
    active_pair: res.active_pair,
    language: res.language,
  };
  if (typeof res.weave_ready === 'boolean') {
    merged.weave_ready = res.weave_ready;
  }
  return merged;
}

export function reconcilePairChoice(store, sendBg) {
  const nextOptions = store.getOptions();
  if (!nextOptions || !Array.isArray(nextOptions.levels) || nextOptions.levels.length === 0) {
    return false;
  }
  const nextChoice = store.getChoice();
  const { changed } = reconcileChoiceLevel(nextChoice, nextOptions);
  if (!changed) return false;

  store.setChoice(nextChoice);
  if (typeof sendBg === 'function') {
    Promise.resolve(sendBg({ action: ACTIONS.SAVE_CHOICE, choice: { ...nextChoice } })).catch((err) => {
      logWarn('popup', 'Failed to persist weave choice', err);
    });
  }
  return true;
}
