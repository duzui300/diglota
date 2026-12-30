import {
  baseCode,
  baseName,
  getAllSupportedPairs,
  getAvailableProfiles,
  getLanguagePair,
  targetCode,
  targetName,
} from '../../lib/language.js';
import { statusInfo } from '../../lib/state.js';

function collectStarterPairIds({ starterPairs, articles, status } = {}) {
  const ids = new Set();
  const addId = (id) => {
    const norm = String(id || '').trim().toLowerCase();
    if (norm) ids.add(norm);
  };
  if (Array.isArray(starterPairs)) {
    starterPairs.forEach(addId);
  } else {
    const statusObj = status !== undefined ? status : statusInfo;
    if (Array.isArray(statusObj?.starter_pairs)) {
      statusObj.starter_pairs.forEach(addId);
    }
  }
  if (Array.isArray(articles) && articles.length) {
    for (const art of articles) {
      if (art && !art.imported && art.language_pair) addId(art.language_pair);
    }
  }
  return ids;
}

function resolveStarterPresetsForBase(base, pair, opts = {}) {
  if (!base) return null;
  if (opts?.starterPresets && Array.isArray(opts.starterPresets[base]) && opts.starterPresets[base].length) {
    return opts.starterPresets[base];
  }
  if (Array.isArray(pair?.base?.starter_presets) && pair.base.starter_presets.length) {
    return pair.base.starter_presets;
  }
  const statusObj = opts?.status !== undefined ? opts.status : statusInfo;
  const fromStatus = statusObj?.starter_presets?.[base];
  if (Array.isArray(fromStatus) && fromStatus.length) {
    return fromStatus;
  }
  const profiles = getAvailableProfiles() || [];
  const prof = profiles.find((p) => String(p?.code || '').trim().toLowerCase() === base);
  if (Array.isArray(prof?.starter_presets) && prof.starter_presets.length) {
    return prof.starter_presets;
  }
  return null;
}

export function isZeroStarterPair(pair = getLanguagePair(), opts = {}) {
  const id = String(typeof pair === 'string' ? pair : (pair?.id || '')).trim().toLowerCase();
  if (!id) return false;
  const starterIds = collectStarterPairIds(opts);
  return !starterIds.has(id);
}

export function recommendedStarterPairId(pair = getLanguagePair(), opts = {}) {
  const starterIds = collectStarterPairIds(opts);
  const base = String(baseCode(pair) || '').toLowerCase();
  const target = String(targetCode(pair) || '').toLowerCase();
  const reverse = target && base ? `${target}-${base}` : '';
  if (reverse && starterIds.has(reverse)) return reverse;
  const supported = getAllSupportedPairs() || [];
  const matching = supported.find((p) => starterIds.has(String(p?.id || '').toLowerCase())
    && (p?.base?.code === base || p?.target?.code === target || p?.base?.code === target));
  if (matching?.id) return matching.id;
  for (const id of starterIds) return id;
  return 'en-es';
}

export function starterPresetsForPair(pair = getLanguagePair(), opts = {}) {
  const base = String(baseCode(pair) || '').toLowerCase();
  const resolved = resolveStarterPresetsForBase(base, pair, opts);
  if (resolved) return resolved;
  const bName = baseName(pair);
  const tName = targetName(pair);
  return [
    {
      id: `${base || 'pair'}-a1-morning`,
      level: 'A1',
      title: `Morning coffee (${bName} → ${tName})`,
      summary: 'A short A1 daily-routine starter to weave right away.',
      text: 'Every morning I walk to the small bakery on the corner before the street gets busy. Warm bread sits near the window and the baker greets each neighbor by name.\n\nI buy a loaf and a cup of coffee, then sit by the park bench for ten quiet minutes before starting my day.',
    },
    {
      id: 'generic-a2-rain',
      level: 'A2',
      title: `Evening train in the rain (${bName} → ${tName})`,
      summary: 'An A2 narrative paragraph with clear everyday vocabulary.',
      text: 'When the evening rain began, commuters gathered under the station roof with dark umbrellas. I boarded the quiet local train and took a window seat.\n\nShop lights reflected along the wet streets outside, turning an ordinary ride home into a calm pause at the end of the afternoon.',
    },
    {
      id: 'generic-b1-reading',
      level: 'B1',
      title: `Why slow reading sticks (${bName} → ${tName})`,
      summary: 'A B1 short essay suited for richer weaving.',
      text: 'Even when short summaries are everywhere, a few uninterrupted paragraphs still teach more than a dozen quick headlines. Following one idea across a scene gives new words real context.\n\nWhen you return to those phrases a day later, the memory of the story helps the vocabulary surface naturally.',
    },
  ];
}
