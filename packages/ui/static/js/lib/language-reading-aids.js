const BUILTIN_READING_AID_DEFAULTS = Object.freeze({
  furigana: Object.freeze({
    kind: 'ruby',
    label: 'Furigana',
    card_field: 'reading',
    card_label: 'Reading (furigana)',
    card_placeholder: 'Reading (hiragana, pinyin…)',
    hydrate_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf\\u3005]',
    split_trailing_okurigana: true,
    aid_script_pattern: '[\\u3040-\\u309f\\u30a0-\\u30ff]',
  }),
  pinyin: Object.freeze({
    kind: 'ruby',
    label: 'Pinyin',
    card_field: 'reading',
    card_label: 'Pinyin reading',
    card_placeholder: 'Pinyin with tone marks',
    aid_script_pattern: '[A-Za-z\\u00c0-\\u024f\\u1e00-\\u1eff]',
    base_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
  }),
  hanja: Object.freeze({
    kind: 'ruby',
    label: 'Hanja',
    card_field: 'hanja',
    card_label: 'Hanja',
    card_placeholder: 'Sino-Korean hanja (e.g. 經濟)',
    card_lang: 'zh-Hant',
    aid_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
    base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
  }),
  tashkeel: Object.freeze({
    kind: 'inline',
    label: 'Tashkeel',
    strip_pattern: '[\\u064b-\\u065f\\u0670]',
    card_field: 'reading',
    card_label: 'Transliteration',
    card_placeholder: 'Latin transliteration (e.g. kitāb)',
  }),
  ipa: Object.freeze({
    kind: 'phonetic',
    label: 'IPA',
    card_field: 'ipa',
    card_label: 'IPA',
    card_placeholder: '/.../',
  }),
});

const regexCache = new Map();

export function compileReadingAidRegex(pattern, flags = 'u') {
  const source = typeof pattern === 'string' ? pattern.trim() : '';
  if (!source) return null;
  const key = `${flags}:${source}`;
  if (regexCache.has(key)) return regexCache.get(key);
  let compiled = null;
  try {
    compiled = new RegExp(source, flags);
  } catch {
    compiled = null;
  }
  regexCache.set(key, compiled);
  return compiled;
}

const OPTIONAL_AID_STR_FIELDS = [
  'prompt_hint',
  'prompt_rule',
  'strip_pattern',
  'card_field',
  'card_label',
  'card_placeholder',
  'card_lang',
  'hydrate_script_pattern',
  'aid_script_pattern',
  'base_script_pattern',
];

export function normalizeReadingAid(aid, role, langCode) {
  const out = {
    id: String(aid.id),
    kind: String(aid.kind || 'ruby'),
    label: String(aid.label || aid.id),
    default_mode: String(aid.default_mode || 'off'),
    applies_to: String(aid.applies_to || 'target'),
    modes: Array.isArray(aid.modes) && aid.modes.length ? [...aid.modes] : ['off'],
    lang: String(aid.lang || langCode || ''),
    role: String(aid.role || role || 'target'),
  };
  for (const key of OPTIONAL_AID_STR_FIELDS) {
    if (typeof aid[key] === 'string' && aid[key]) out[key] = aid[key];
  }
  if (typeof aid.split_trailing_okurigana === 'boolean') {
    out.split_trailing_okurigana = aid.split_trailing_okurigana;
  }
  return out;
}

export function resolveReadingAidMeta(aid, role, langCode) {
  if (!aid || !aid.id) return null;
  const normalized = normalizeReadingAid(aid, role, langCode);
  const fallback = BUILTIN_READING_AID_DEFAULTS[normalized.id.trim().toLowerCase()] || null;
  if (!fallback) return normalized;
  const merged = { ...normalized };
  for (const key of OPTIONAL_AID_STR_FIELDS) {
    if (!merged[key] && typeof fallback[key] === 'string' && fallback[key]) {
      merged[key] = fallback[key];
    }
  }
  if (typeof merged.split_trailing_okurigana !== 'boolean' && fallback.split_trailing_okurigana) {
    merged.split_trailing_okurigana = true;
  }
  return merged;
}

export function defaultReadingAids({ kinds = ['ruby', 'inline'] } = {}) {
  const allowed = Array.isArray(kinds) && kinds.length
    ? new Set(kinds.map((k) => String(k).trim().toLowerCase()))
    : null;
  return Object.entries(BUILTIN_READING_AID_DEFAULTS)
    .map(([id, spec]) => resolveReadingAidMeta({ id, ...spec }))
    .filter((aid) => aid && (!allowed || allowed.has(aid.kind.toLowerCase())));
}

function appendUniqueAid(out, seen, aid, role, langCode) {
  if (!aid || !aid.id) return;
  const key = `${aid.id}:${langCode || ''}:${role || ''}`;
  if (seen.has(key)) return;
  seen.add(key);
  out.push(normalizeReadingAid(aid, role, langCode));
}

function collectRoleReadingAids(out, seen, profile, role) {
  const aids = profile?.reading_aids || [];
  for (const aid of aids) {
    if (aid.applies_to === role || aid.applies_to === 'both') {
      appendUniqueAid(out, seen, aid, role, profile?.code);
    }
  }
}

export function activeReadingAids(pair) {
  if (!pair || typeof pair !== 'object') return [];
  const out = [];
  const seen = new Set();

  if (Array.isArray(pair.reading_aids)) {
    for (const aid of pair.reading_aids) {
      const role = aid?.role || 'target';
      const fallbackLang = role === 'base' ? pair.base?.code : pair.target?.code;
      appendUniqueAid(out, seen, aid, role, aid?.lang || fallbackLang);
    }
    return out;
  }

  collectRoleReadingAids(out, seen, pair.target, 'target');
  collectRoleReadingAids(out, seen, pair.base, 'base');
  return out;
}

export function registeredReadingAids({
  kinds = ['ruby', 'inline'],
  pair = null,
  pairs = [],
  profiles = [],
} = {}) {
  const allowed = Array.isArray(kinds) && kinds.length
    ? new Set(kinds.map((k) => String(k).trim().toLowerCase()))
    : null;
  const byId = new Map();
  const collect = (aid) => {
    if (!aid || !aid.id) return;
    const id = String(aid.id).trim().toLowerCase();
    const kind = String(aid.kind || 'ruby').trim().toLowerCase();
    if (!id || (allowed && !allowed.has(kind))) return;
    if (!byId.has(id)) {
      byId.set(id, normalizeReadingAid({ ...aid, id, kind }));
    }
  };
  const collectProfile = (profile) => {
    for (const aid of (profile?.reading_aids || [])) collect(aid);
  };
  const collectPair = (p) => {
    if (!p || typeof p !== 'object') return;
    if (Array.isArray(p.reading_aids)) {
      for (const aid of p.reading_aids) collect(aid);
    }
    collectProfile(p.target);
    collectProfile(p.base);
  };

  if (pair) collectPair(pair);
  for (const p of pairs) collectPair(p);
  for (const prof of profiles) collectProfile(prof);
  return [...byId.values()];
}

export function registeredReadingAidIds(options = {}) {
  return registeredReadingAids(options).map((aid) => aid.id);
}

export function isRegisteredReadingAid(id, options = {}) {
  const key = String(id || '').trim().toLowerCase();
  if (!key) return false;
  return registeredReadingAidIds(options).includes(key);
}
