function normalizeReadingAid(aid, role, langCode) {
  return {
    id: String(aid.id),
    kind: String(aid.kind || 'ruby'),
    label: String(aid.label || aid.id),
    default_mode: String(aid.default_mode || 'off'),
    applies_to: String(aid.applies_to || 'target'),
    modes: Array.isArray(aid.modes) && aid.modes.length ? [...aid.modes] : ['off'],
    lang: String(aid.lang || langCode || ''),
    role: String(aid.role || role || 'target'),
  };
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
      byId.set(id, {
        id,
        kind,
        label: String(aid.label || aid.id),
        default_mode: String(aid.default_mode || 'off'),
        applies_to: String(aid.applies_to || 'target'),
        modes: Array.isArray(aid.modes) && aid.modes.length ? [...aid.modes] : ['off'],
      });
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
