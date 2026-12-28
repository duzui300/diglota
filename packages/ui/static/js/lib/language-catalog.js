export function normalizeCode(code) {
  return String(code || '').trim().toLowerCase();
}

export function cloneReadingAid(aid) {
  if (!aid || typeof aid !== 'object') return null;
  return { ...aid, modes: Array.isArray(aid.modes) ? [...aid.modes] : ['off'] };
}

export function cloneList(primary, fallback = []) {
  return Array.isArray(primary) ? [...primary] : [...(fallback || [])];
}

export function cloneAids(primary, fallback = []) {
  const src = Array.isArray(primary) ? primary : (Array.isArray(fallback) ? fallback : []);
  return src.map(cloneReadingAid).filter(Boolean);
}

export function cloneProfile(profile) {
  return {
    ...profile,
    tts_locales: cloneList(profile.tts_locales),
    stopwords: cloneList(profile.stopwords),
    derived_suffixes: cloneList(profile.derived_suffixes),
    abbreviations: cloneList(profile.abbreviations),
    proficiency_levels: cloneList(profile.proficiency_levels),
    reading_aids: cloneAids(profile.reading_aids),
    stem_rules: profile.stem_rules && typeof profile.stem_rules === 'object' ? { ...profile.stem_rules } : {},
  };
}

export function clonePair(pair) {
  return {
    ...pair,
    base: cloneProfile(pair.base),
    target: cloneProfile(pair.target),
    reading_aids: Array.isArray(pair.reading_aids) ? cloneAids(pair.reading_aids) : undefined,
  };
}

export function mergeProfile(fallback, incoming) {
  if (!incoming || typeof incoming !== 'object') return cloneProfile(fallback);
  return {
    ...fallback,
    ...incoming,
    tts_locales: Array.isArray(incoming.tts_locales) && incoming.tts_locales.length
      ? [...incoming.tts_locales]
      : cloneList(fallback.tts_locales),
    stopwords: cloneList(incoming.stopwords, fallback.stopwords),
    derived_suffixes: cloneList(incoming.derived_suffixes, fallback.derived_suffixes),
    abbreviations: cloneList(incoming.abbreviations, fallback.abbreviations),
    proficiency_levels: cloneList(incoming.proficiency_levels, fallback.proficiency_levels),
    reading_aids: cloneAids(incoming.reading_aids, fallback.reading_aids),
    stem_rules: incoming.stem_rules && typeof incoming.stem_rules === 'object'
      ? { ...incoming.stem_rules }
      : { ...(fallback.stem_rules || {}) },
  };
}

export function emptyProfileDefaults(overrides) {
  return {
    script: 'latin', direction: 'ltr', word_spaced: true, cased: true, nouns_capitalized: false,
    min_word_length: 3, min_stem_length: 3, min_source_length: 4,
    derived_suffixes: [], abbreviations: [], stem_rules: {}, tts_locales: [],
    accent_chars: '', stopwords: [], reading_aids: [],
    ...overrides,
  };
}

export function isFullProfilePayload(profile) {
  if (!profile || typeof profile !== 'object') return false;
  return (
    Array.isArray(profile.stopwords)
    && Array.isArray(profile.abbreviations)
    && typeof profile.accent_chars === 'string'
    && Boolean(profile.stem_rules && typeof profile.stem_rules === 'object')
  );
}

export function findProfileByCode(profiles, code) {
  const needle = normalizeCode(code);
  if (!needle || !Array.isArray(profiles)) return null;
  return profiles.find((p) => normalizeCode(p?.code) === needle) || null;
}

export function pairLabel(pair) {
  if (!pair) return '';
  const base = pair.base && pair.base.name ? String(pair.base.name).trim() : '';
  const target = pair.target && pair.target.name ? String(pair.target.name).trim() : '';
  if (base && target) return `${base} → ${target}`;
  return pair.label || pair.id || '';
}

function matchesPairId(pair, normalizedId) {
  return Boolean(
    pair && (
      normalizeCode(pair.id) === normalizedId
      || (Array.isArray(pair.aliases) && pair.aliases.some((alias) => normalizeCode(alias) === normalizedId))
    ),
  );
}

export function lookupLanguagePair(
  pairOrId,
  {
    activePair = null,
    availablePairs = [],
    availableProfiles = [],
    includeActive = true,
    fallback = activePair,
  } = {},
) {
  if (!pairOrId) return fallback;
  if (typeof pairOrId === 'object' && pairOrId.base && pairOrId.target) return pairOrId;
  const id = normalizeCode(pairOrId);
  if (!id) return fallback;

  if (includeActive && matchesPairId(activePair, id)) return activePair;
  const known = availablePairs.find((pair) => matchesPairId(pair, id));
  if (known) return clonePair(known);

  const parts = id.split('-');
  if (parts.length === 2 && parts[0] && parts[1] && parts[0] !== parts[1]) {
    const baseProfile = findProfileByCode(availableProfiles, parts[0]);
    const targetProfile = findProfileByCode(availableProfiles, parts[1]);
    if (baseProfile && targetProfile) {
      return {
        id: `${baseProfile.code}-${targetProfile.code}`,
        label: `${baseProfile.name} → ${targetProfile.name}`,
        base: cloneProfile(baseProfile),
        target: cloneProfile(targetProfile),
      };
    }
  }
  return fallback;
}

export function buildAllSupportedPairs({
  availablePairs = [],
  availableProfiles = [],
  activePair = null,
  enrichProfile = cloneProfile,
} = {}) {
  const knownById = new Map();
  for (const pair of availablePairs) {
    const id = normalizeCode(pair?.id);
    if (id) knownById.set(id, pair);
  }
  if (activePair?.id && !knownById.has(normalizeCode(activePair.id))) {
    knownById.set(normalizeCode(activePair.id), activePair);
  }

  const profileMap = new Map();
  for (const prof of availableProfiles) {
    const code = normalizeCode(prof?.code);
    if (!code || !prof?.name) continue;
    profileMap.set(code, enrichProfile(prof));
  }

  const profiles = [...profileMap.values()];
  const result = [];
  const seenIds = new Set();

  if (profiles.length >= 2) {
    for (const base of profiles) {
      const baseCodeNorm = normalizeCode(base.code);
      for (const target of profiles) {
        const targetCodeNorm = normalizeCode(target.code);
        if (!baseCodeNorm || !targetCodeNorm || baseCodeNorm === targetCodeNorm) continue;
        const id = `${base.code}-${target.code}`;
        const idKey = normalizeCode(id);
        if (seenIds.has(idKey)) continue;
        seenIds.add(idKey);
        const known = knownById.get(idKey);
        if (known) {
          result.push(clonePair({
            ...known,
            id: known.id || id,
            label: known.label || `${base.name} → ${target.name}`,
            base: mergeProfile(base, known.base),
            target: mergeProfile(target, known.target),
          }));
        } else {
          result.push({
            id,
            label: `${base.name} → ${target.name}`,
            base: cloneProfile(base),
            target: cloneProfile(target),
          });
        }
      }
    }
  }

  for (const pair of [...availablePairs, activePair]) {
    const idKey = normalizeCode(pair?.id);
    if (!idKey || seenIds.has(idKey) || !pair?.base || !pair?.target) continue;
    seenIds.add(idKey);
    result.push(clonePair(pair));
  }

  return result;
}

export function findSupportedPairById(pairId, catalog = {}) {
  const id = normalizeCode(pairId);
  if (!id) return null;
  const hit = buildAllSupportedPairs(catalog).find((p) => normalizeCode(p?.id) === id);
  if (hit) return hit;
  const active = catalog.activePair || null;
  return active && normalizeCode(active.id) === id ? active : null;
}
