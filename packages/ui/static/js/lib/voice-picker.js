/**
 * Shared TTS voice-picker constants and grouped <select> renderer used by
 * both Settings (modals/settings-tts.js) and the Read-Aloud Player
 * (components/read-player.js).
 */

import { escapeHtml } from './dom.js';
import { getPreferOnlineBrowserVoices } from './language.js';
export { effectiveProviderForRole } from './speech-neural.js';

export const DEFAULT_REMOTE_VOICES = [
  { id: 'alloy', name: 'Alloy' },
  { id: 'ash', name: 'Ash' },
  { id: 'coral', name: 'Coral' },
  { id: 'echo', name: 'Echo' },
  { id: 'fable', name: 'Fable' },
  { id: 'nova', name: 'Nova' },
  { id: 'onyx', name: 'Onyx' },
  { id: 'sage', name: 'Sage' },
  { id: 'shimmer', name: 'Shimmer' },
];

export const ENGINE_DISPLAY_LABELS = Object.freeze({
  browser_neural: 'Kokoro ONNX',
  kokoro: 'Kokoro',
  openedai: 'OpenedAI',
  openai: 'OpenAI',
});

export function engineLabelFor(provider) {
  return ENGINE_DISPLAY_LABELS[provider] || 'Neural';
}

export function browserAutoLabel() {
  return getPreferOnlineBrowserVoices()
    ? 'Auto (prefer online browser voice)'
    : 'Auto (highest-ranked browser voice)';
}

function buildSelectSignature(autoLabel, flatOptions, groups, extraValue, extraLabel) {
  const flatSig = flatOptions.map((o) => `${o.value}=${o.label}`).join('|');
  const groupSig = groups
    .map((g) => `[${g.label}]${(g.options || []).map((o) => `${o.value}=${o.label}`).join('|')}`)
    .join('|');
  return `${autoLabel}||${flatSig}||${groupSig}||${extraValue || ''}=${extraLabel || ''}`;
}

export function fillGroupedSelect(
  sel,
  {
    autoLabel,
    groups = [],
    flatOptions = [],
    sig = null,
    formatUnknownLabel = null,
    allowUnknown = typeof formatUnknownLabel === 'function',
  },
  currentVal = '',
) {
  if (!sel) return;
  const validFlat = flatOptions.filter((opt) => opt && opt.value);
  const validGroups = groups
    .map((g) => ({
      label: g?.label || '',
      options: (g?.options || []).filter((o) => o && o.value),
    }))
    .filter((g) => g.options.length > 0);

  const knownValues = new Set(['']);
  for (const opt of validFlat) knownValues.add(opt.value);
  for (const group of validGroups) {
    for (const opt of group.options) knownValues.add(opt.value);
  }
  const normalizedVal = currentVal ? String(currentVal) : '';
  const isUnknown = Boolean(normalizedVal && !knownValues.has(normalizedVal));
  const extraValue = isUnknown && allowUnknown ? normalizedVal : '';
  const unknownFormatter = typeof formatUnknownLabel === 'function' ? formatUnknownLabel : (val) => val;
  const extraLabel = extraValue ? unknownFormatter(extraValue) : '';
  const nextSig = sig != null
    ? `${sig}||${extraValue}=${extraLabel}`
    : buildSelectSignature(autoLabel, validFlat, validGroups, extraValue, extraLabel);

  if (sel.dataset?.sig !== nextSig) {
    const parts = [`<option value="">${escapeHtml(autoLabel)}</option>`];
    for (const opt of validFlat) {
      parts.push(`<option value="${escapeHtml(opt.value)}">${escapeHtml(opt.label)}</option>`);
    }
    for (const group of validGroups) {
      const inner = group.options
        .map((opt) => `<option value="${escapeHtml(opt.value)}">${escapeHtml(opt.label)}</option>`)
        .join('');
      parts.push(`<optgroup label="${escapeHtml(group.label)}">${inner}</optgroup>`);
    }
    if (extraValue) {
      parts.push(`<option value="${escapeHtml(extraValue)}">${escapeHtml(extraLabel)}</option>`);
    }
    sel.innerHTML = parts.join('');
    if (sel.dataset) sel.dataset.sig = nextSig;
  }
  sel.value = isUnknown && !allowUnknown ? '' : normalizedVal;
}
