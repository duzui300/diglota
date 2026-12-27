/**
 * Shared TTS voice-picker constants and grouped <select> renderer used by
 * both Settings (modals/settings-tts.js) and the Read-Aloud Player
 * (components/read-player.js).
 */

import { escapeHtml } from './dom.js';
import { getPreferOnlineBrowserVoices, normalizeLocaleTag } from './language.js';
export { effectiveProviderForRole } from './speech-neural.js';

const KOKORO_PROVIDER_IDS = new Set(['browser_neural', 'kokoro', 'kokoro_local']);
const KOKORO_PREFIX_LANG_MAP = Object.freeze({
  a: 'en',
  b: 'en',
  e: 'es',
  f: 'fr',
  h: 'hi',
  i: 'it',
  j: 'ja',
  p: 'pt',
  z: 'zh',
});
const KOKORO_VOICE_ID_RE = /^([abefhijpz])[fm]_/i;

function normalizePrimaryLang(tag) {
  const norm = normalizeLocaleTag(tag).toLowerCase();
  return norm ? norm.split('-')[0] : '';
}

export function inferNeuralVoiceLang(voice, provider = '') {
  const rawLang = normalizeLocaleTag(voice?.lang);
  if (rawLang) return rawLang;
  const normProvider = String(provider || '').trim().toLowerCase();
  if (!KOKORO_PROVIDER_IDS.has(normProvider)) return '';
  const id = String(voice?.id || voice?.name || '').trim();
  const match = KOKORO_VOICE_ID_RE.exec(id);
  return match ? (KOKORO_PREFIX_LANG_MAP[match[1].toLowerCase()] || '') : '';
}

export function formatNeuralVoiceLabel(voice, { provider = '', labelPrefix = '' } = {}) {
  const id = String(voice?.id || voice?.name || '').trim();
  if (!id) return '';
  const name = String(voice?.name || id).trim();
  const displayLang = inferNeuralVoiceLang(voice, provider);
  const baseLabel = displayLang ? `${name} (${displayLang})` : name;
  return labelPrefix ? `${labelPrefix}${baseLabel}` : baseLabel;
}

export function buildNeuralVoiceSelectOptions(
  voices,
  { langCode = '', langLabel = '', provider = '', labelPrefix = '' } = {},
) {
  const list = Array.isArray(voices) ? voices : [];
  const wantPrimary = normalizePrimaryLang(langCode);
  const matching = [];
  const otherTagged = [];
  const otherUntagged = [];

  for (let index = 0; index < list.length; index += 1) {
    const raw = list[index];
    const voice = typeof raw === 'string' ? { id: raw, name: raw, lang: '' } : raw;
    const value = String(voice?.id || voice?.name || '').trim();
    if (!value) continue;
    const displayLang = inferNeuralVoiceLang(voice, provider);
    const primaryLang = normalizePrimaryLang(displayLang);
    const option = {
      value,
      label: formatNeuralVoiceLabel(voice, { provider, labelPrefix }),
    };
    if (wantPrimary && primaryLang === wantPrimary) {
      matching.push(option);
    } else if (displayLang) {
      otherTagged.push({
        option,
        primaryLang,
        displayLang: displayLang.toLowerCase(),
        name: String(voice?.name || value).toLowerCase(),
        index,
      });
    } else {
      otherUntagged.push(option);
    }
  }

  otherTagged.sort((a, b) => (
    a.primaryLang.localeCompare(b.primaryLang)
    || a.displayLang.localeCompare(b.displayLang)
    || a.name.localeCompare(b.name)
    || (a.index - b.index)
  ));

  if (!matching.length && !otherTagged.length) {
    return { groups: [], flatOptions: otherUntagged };
  }

  const groups = [];
  if (matching.length) {
    const groupTitle = langLabel || wantPrimary || 'Matching';
    groups.push({ label: `${groupTitle} voices`, options: matching });
  }
  if (otherTagged.length) {
    groups.push({ label: 'Other languages', options: otherTagged.map((item) => item.option) });
  }
  if (otherUntagged.length) {
    groups.push({ label: 'Other voices', options: otherUntagged });
  }
  return { groups, flatOptions: [] };
}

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
