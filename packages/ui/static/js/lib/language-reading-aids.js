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

function mergeMissingAidFields(target, source) {
  if (!target || !source) return target;
  for (const key of OPTIONAL_AID_STR_FIELDS) {
    if (!target[key] && typeof source[key] === 'string' && source[key]) {
      target[key] = source[key];
    }
  }
  if (typeof target.split_trailing_okurigana !== 'boolean' && typeof source.split_trailing_okurigana === 'boolean') {
    target.split_trailing_okurigana = source.split_trailing_okurigana;
  }
  return target;
}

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

function allowedKindsSet(kinds) {
  return Array.isArray(kinds) && kinds.length
    ? new Set(kinds.map((k) => String(k).trim().toLowerCase()))
    : null;
}

function hasCustomCatalogSources(options) {
  return Boolean(
    options && (options.pair !== undefined || options.pairs !== undefined || options.profiles !== undefined),
  );
}

function cloneAidEntry(entry) {
  return { ...entry, modes: [...entry.modes] };
}

function freezeAidEntry(entry) {
  if (Array.isArray(entry.modes)) Object.freeze(entry.modes);
  return Object.freeze(entry);
}

export function buildReadingAidIndex({
  pair = null,
  pairs = [],
  profiles = [],
} = {}) {
  const byId = new Map();
  const collect = (aid) => {
    if (!aid || !aid.id) return;
    const id = String(aid.id).trim().toLowerCase();
    const kind = String(aid.kind || 'ruby').trim().toLowerCase();
    if (!id) return;
    const normalized = normalizeReadingAid({ ...aid, id, kind });
    if (!byId.has(id)) {
      byId.set(id, normalized);
    } else {
      mergeMissingAidFields(byId.get(id), normalized);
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
  for (const entry of byId.values()) freezeAidEntry(entry);
  return byId;
}

export function resolveReadingAidMeta(aid, role, langCode, catalogOptions = null) {
  const isBareId = typeof aid === 'string';
  const rawId = isBareId ? aid : aid?.id;
  const key = String(rawId || '').trim().toLowerCase();
  if (!key) return null;

  let registered = null;
  if (catalogOptions) {
    if (catalogOptions.index instanceof Map && !hasCustomCatalogSources(catalogOptions)) {
      registered = catalogOptions.index.get(key) || null;
    } else {
      registered = buildReadingAidIndex(catalogOptions).get(key) || null;
    }
  }

  if (isBareId) {
    return registered
      ? normalizeReadingAid(registered, role || registered.role, langCode || registered.lang)
      : normalizeReadingAid({ id: key }, role, langCode);
  }

  const normalized = normalizeReadingAid(aid, role, langCode);
  if (!registered) return normalized;
  return mergeMissingAidFields({ ...normalized }, registered);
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

export function registeredReadingAids(options = {}) {
  const {
    kinds = ['ruby', 'inline'],
    pair = null,
    pairs = [],
    profiles = [],
    index = null,
  } = options || {};
  const allowed = allowedKindsSet(kinds);

  if (index instanceof Map && !hasCustomCatalogSources(options)) {
    const out = [];
    for (const entry of index.values()) {
      if (!allowed || allowed.has(entry.kind)) out.push(cloneAidEntry(entry));
    }
    return out;
  }

  const byId = new Map();
  const collect = (aid) => {
    if (!aid || !aid.id) return;
    const id = String(aid.id).trim().toLowerCase();
    const kind = String(aid.kind || 'ruby').trim().toLowerCase();
    if (!id || (allowed && !allowed.has(kind))) return;
    const normalized = normalizeReadingAid({ ...aid, id, kind });
    if (!byId.has(id)) {
      byId.set(id, normalized);
    } else {
      mergeMissingAidFields(byId.get(id), normalized);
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
  if (options?.index instanceof Map && !hasCustomCatalogSources(options)) {
    const allowed = allowedKindsSet(options.kinds === undefined ? ['ruby', 'inline'] : options.kinds);
    const out = [];
    for (const entry of options.index.values()) {
      if (!allowed || allowed.has(entry.kind)) out.push(entry.id);
    }
    return out;
  }
  return registeredReadingAids(options).map((aid) => aid.id);
}

export function isRegisteredReadingAid(id, options = {}) {
  const key = String(id || '').trim().toLowerCase();
  if (!key) return false;
  if (options?.index instanceof Map && !hasCustomCatalogSources(options)) {
    const entry = options.index.get(key);
    if (!entry) return false;
    const allowed = allowedKindsSet(options.kinds === undefined ? ['ruby', 'inline'] : options.kinds);
    return !allowed || allowed.has(entry.kind);
  }
  return registeredReadingAidIds(options).includes(key);
}
