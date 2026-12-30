import {
  applyReplacements,
  foldOrthographyUnit,
  normalizeApostrophes,
} from './language-orthography.js';
import { getLanguagePair, minStemLength } from './language-state.js';
import {
  KANJI_CHAR_RE,
  TRIM_PUNCT_RE,
  foldForCompare,
  getTargetStopwordSet,
} from './language-tokenize.js';

const CONTENT_WORD_SPLIT_RE = /[\s/,(]+/;
const TOKEN_PATTERN_CACHE = new Map();
const KANA_GODAN_CACHE = new WeakMap();

function compileTokenPattern(pattern) {
  if (typeof pattern !== 'string' || !pattern) return null;
  let compiled = TOKEN_PATTERN_CACHE.get(pattern);
  if (!compiled) {
    compiled = new RegExp(pattern, 'g');
    TOKEN_PATTERN_CACHE.set(pattern, compiled);
  }
  return compiled;
}

function longestToken(tokens) {
  return tokens.reduce((best, tok) => (tok.length > best.length ? tok : best), tokens[0]);
}

function extractContentWord(word, rules, profile) {
  const raw = String(word || '').trim();
  if (!raw) return '';
  if (profile && profile.script === 'kana') {
    const normalized = raw.normalize('NFKC');
    const pattern = (typeof rules?.token_pattern === 'string' && rules.token_pattern)
      || (typeof profile?.word_pattern === 'string' && profile.word_pattern)
      || '';
    const tokenRe = compileTokenPattern(pattern);
    const tokens = tokenRe ? normalized.match(tokenRe) : null;
    if (!tokens || !tokens.length) return normalized.replace(TRIM_PUNCT_RE, '');
    const kanjiTokens = tokens.filter((tok) => KANJI_CHAR_RE.test(tok));
    return longestToken(kanjiTokens.length ? kanjiTokens : tokens);
  }
  const pieces = raw
    .split(CONTENT_WORD_SPLIT_RE)
    .map((p) => p.replace(TRIM_PUNCT_RE, ''))
    .filter(Boolean);
  if (!pieces.length) return raw.replace(TRIM_PUNCT_RE, '');
  return longestToken(pieces);
}

function normalizeForStem(cleaned, rules, profile) {
  const mode = rules.normalize;
  const useNfkc = mode === 'nfkc'
    || profile.script === 'cjk'
    || profile.script === 'kana'
    || profile.script === 'hangul';
  let text;
  if (useNfkc) {
    text = cleaned.normalize('NFKC').toLowerCase();
  } else if (mode === 'nfc') {
    text = normalizeApostrophes(cleaned.normalize('NFC').toLowerCase());
  } else {
    text = foldOrthographyUnit(cleaned);
  }
  return { text, useNfkc };
}

function intRule(value, defaultValue) {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return Math.trunc(value);
  }
  return defaultValue;
}

function stripProclitics(text, rules, minStem = 1) {
  const proclitics = Array.isArray(rules.strip_proclitics) ? rules.strip_proclitics : [];
  const explicitMin = intRule(rules.min_proclitic_stem, 0);
  for (const prefix of proclitics) {
    if (typeof prefix !== 'string' || !prefix || !text.startsWith(prefix)) continue;
    const requiredRem = explicitMin > 0 ? explicitMin : (prefix.endsWith("'") ? 1 : Math.max(1, minStem));
    if (text.length - prefix.length >= requiredRem) {
      return text.slice(prefix.length);
    }
  }
  return text;
}

function stripListedPrefix(text, prefixes, minRem) {
  if (!Array.isArray(prefixes)) return { text, stripped: false };
  const req = Math.max(1, minRem);
  for (const prefix of prefixes) {
    if (typeof prefix === 'string' && prefix && text.startsWith(prefix) && text.length - prefix.length >= req) {
      return { text: text.slice(prefix.length), stripped: true };
    }
  }
  return { text, stripped: false };
}

function stripInfixes(text, rules, minStem) {
  const infixes = Array.isArray(rules.strip_infixes) ? rules.strip_infixes : [];
  if (!infixes.length) return { text, stripped: false };
  const req = Math.max(1, intRule(rules.min_infix_stem, minStem));
  for (const pair of infixes) {
    if (!Array.isArray(pair) || pair.length !== 2) continue;
    const lead = String(pair[0] || '');
    const infix = String(pair[1] || '');
    if (!lead || !infix) continue;
    const combined = lead + infix;
    if (text.startsWith(combined) && text.length - combined.length >= req) {
      return { text: lead + text.slice(combined.length), stripped: true };
    }
  }
  return { text, stripped: false };
}

function isPrefixPreserved(text, rules) {
  return Array.isArray(rules.prefix_preserve_words) && rules.prefix_preserve_words.includes(text);
}

function stripPreSuffixes(text, rules) {
  const preSuffixes = Array.isArray(rules.pre_suffixes) ? rules.pre_suffixes : [];
  const rawPreMinLen = intRule(rules.pre_suffix_min_len, 7);
  const preMinLen = rawPreMinLen > 0 ? rawPreMinLen : 7;
  if (!preSuffixes.length || text.length < preMinLen) return text;
  for (const suffix of preSuffixes) {
    if (suffix && text.endsWith(suffix) && text.length > suffix.length) {
      return text.slice(0, -suffix.length);
    }
  }
  return text;
}

function lookupIrregular(text, rules) {
  const irregulars = rules.irregulars && typeof rules.irregulars === 'object' ? rules.irregulars : null;
  if (irregulars && Object.prototype.hasOwnProperty.call(irregulars, text)) {
    return String(irregulars[text]);
  }
  return null;
}

function hasHangulJongseong(ch) {
  if (!ch) return false;
  const code = ch.charCodeAt(0);
  return code >= 0xac00 && code <= 0xd7a3 && ((code - 0xac00) % 28) !== 0;
}

function matchSuffix(text, suffixes, predicate) {
  if (!Array.isArray(suffixes)) return null;
  for (const suffix of suffixes) {
    if (typeof suffix === 'string' && suffix && text.endsWith(suffix)) {
      const candidate = text.slice(0, -suffix.length);
      if (predicate(candidate, suffix)) {
        return { candidate, suffix };
      }
    }
  }
  return null;
}

function stripHangulVerbEnding(text, rules) {
  const verbEndings = Array.isArray(rules.verb_endings) ? rules.verb_endings : rules.suffixes;
  const matched = matchSuffix(
    text,
    verbEndings,
    (candidate, ending) => candidate.length >= 1 && (ending.length >= 2 || candidate.length >= 2),
  );
  if (!matched) return null;
  const { candidate, suffix: ending } = matched;
  const contractedEndings = rules.contracted_endings
    && typeof rules.contracted_endings === 'object'
    && !Array.isArray(rules.contracted_endings)
    ? rules.contracted_endings
    : null;
  if (
    contractedEndings
    && Object.prototype.hasOwnProperty.call(contractedEndings, ending)
    && !hasHangulJongseong(candidate[candidate.length - 1])
  ) {
    return `${candidate}${contractedEndings[ending]}`;
  }
  return candidate;
}

function stripHangulDictionaryEnding(text, rules) {
  const dictEnding = typeof rules.dictionary_ending === 'string' && rules.dictionary_ending
    ? rules.dictionary_ending
    : '';
  if (!dictEnding || !text.endsWith(dictEnding)) return null;
  const candidate = text.slice(0, -dictEnding.length);
  return candidate || null;
}

function stripHangulCompoundParticle(text, rules) {
  if (text.length < 3) return null;
  const minCompoundStem = intRule(rules.min_compound_particle_stem, 2);
  const matched = matchSuffix(
    text,
    rules.compound_particles,
    (candidate) => candidate.length >= minCompoundStem,
  );
  return matched ? matched.candidate : null;
}

function stripHangulSingleParticle(text, rules) {
  const matched = matchSuffix(
    text,
    rules.single_char_suffixes,
    (candidate) => candidate.length >= 1,
  );
  return matched ? matched.candidate : null;
}

const HANGUL_SUFFIX_STAGES = [
  stripHangulVerbEnding,
  stripHangulDictionaryEnding,
  stripHangulCompoundParticle,
  stripHangulSingleParticle,
];

function stripHangulSuffixes(text, rules) {
  if (text.length <= 1) return { trimmed: text, stripped: false };
  for (const stage of HANGUL_SUFFIX_STAGES) {
    const trimmed = stage(text, rules);
    if (trimmed !== null) {
      return { trimmed, stripped: true };
    }
  }
  return { trimmed: text, stripped: false };
}

function arrayMatchesSnapshot(arr, snapshot) {
  if (!arr) return snapshot.length === 0;
  if (arr.length !== snapshot.length) return false;
  for (let i = 0; i < arr.length; i += 1) {
    if (arr[i] !== snapshot[i]) return false;
  }
  return true;
}

function getKanaGodanConfig(rules) {
  const godanIRow = typeof rules.godan_i_row === 'string' ? rules.godan_i_row : '';
  const godanARow = typeof rules.godan_a_row === 'string' ? rules.godan_a_row : '';
  const rawI = Array.isArray(rules.godan_i_suffixes) ? rules.godan_i_suffixes : null;
  const rawA = Array.isArray(rules.godan_a_suffixes) ? rules.godan_a_suffixes : null;
  const rawAReq = Array.isArray(rules.godan_a_required_suffixes) ? rules.godan_a_required_suffixes : null;

  let cached = KANA_GODAN_CACHE.get(rules);
  if (
    !cached
    || !arrayMatchesSnapshot(rawI, cached.iSnapshot)
    || !arrayMatchesSnapshot(rawA, cached.aSnapshot)
    || !arrayMatchesSnapshot(rawAReq, cached.aReqSnapshot)
  ) {
    cached = {
      iSnapshot: rawI ? rawI.slice() : [],
      aSnapshot: rawA ? rawA.slice() : [],
      aReqSnapshot: rawAReq ? rawAReq.slice() : [],
      godanISuffixes: new Set(rawI || []),
      godanASuffixes: new Set(rawA || []),
      godanARequired: new Set(rawAReq || []),
    };
    KANA_GODAN_CACHE.set(rules, cached);
  }

  return {
    godanIRow,
    godanARow,
    godanISuffixes: cached.godanISuffixes,
    godanASuffixes: cached.godanASuffixes,
    godanARequired: cached.godanARequired,
  };
}

function isValidKanaCandidate(candidate) {
  return Boolean(candidate && (KANJI_CHAR_RE.test(candidate) || candidate.length >= 2));
}

function trimKanaGodanRow(candidate, suffix, config) {
  let rows = '';
  if (config.godanISuffixes.has(suffix)) rows += config.godanIRow;
  if (config.godanASuffixes.has(suffix)) rows += config.godanARow;
  if (!rows || candidate.length < 2 || !rows.includes(candidate[candidate.length - 1])) {
    return null;
  }
  const trimmed = candidate.slice(0, -1);
  if (KANJI_CHAR_RE.test(trimmed) || (suffix.length >= 2 && trimmed.length >= 2)) {
    return trimmed;
  }
  return null;
}

function stripKanaSuffixes(text, rules) {
  if (text.length <= 1) return { trimmed: text, stripped: false };
  const suffixes = Array.isArray(rules.suffixes) ? rules.suffixes : [];
  if (!suffixes.length) return { trimmed: text, stripped: false };

  const config = getKanaGodanConfig(rules);
  for (const suffix of suffixes) {
    if (typeof suffix !== 'string' || !suffix || !text.endsWith(suffix)) continue;
    const candidate = text.slice(0, -suffix.length);
    if (!isValidKanaCandidate(candidate)) continue;
    const trimmed = trimKanaGodanRow(candidate, suffix, config);
    if (trimmed !== null) {
      return { trimmed, stripped: true };
    }
    if (config.godanARequired.has(suffix)) continue;
    return { trimmed: candidate, stripped: true };
  }
  return { trimmed: text, stripped: false };
}

const SCRIPT_SUFFIX_STRIPPERS = {
  hangul: stripHangulSuffixes,
  kana: stripKanaSuffixes,
};

function stripGenericSuffixes(text, rules, minStem, minWordForSuffix) {
  if (text.length >= minWordForSuffix) {
    const matched = matchSuffix(text, rules.suffixes, (candidate) => candidate.length >= minStem);
    if (matched) {
      return { trimmed: matched.candidate, stripped: true };
    }
  }

  const minSingle = intRule(rules.min_single_char_stem, 1);
  const matched = matchSuffix(
    text,
    rules.single_char_suffixes,
    (candidate) => candidate.length >= minSingle,
  );
  if (matched) {
    return { trimmed: matched.candidate, stripped: true };
  }

  return { trimmed: text, stripped: false };
}

function stripSuffixes(text, rules, profile, minStem, minWordForSuffix) {
  const stripper = Object.prototype.hasOwnProperty.call(SCRIPT_SUFFIX_STRIPPERS, profile.script)
    ? SCRIPT_SUFFIX_STRIPPERS[profile.script]
    : null;
  if (stripper) {
    return stripper(text, rules);
  }
  return stripGenericSuffixes(text, rules, minStem, minWordForSuffix);
}

function applyPostSuffixReplacements(trimmed, rules, minStem) {
  if (!Array.isArray(rules.post_suffix_replacements)) return trimmed;
  for (const pair of rules.post_suffix_replacements) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0] && trimmed.endsWith(pair[0])) {
      const replaced = trimmed.slice(0, -pair[0].length) + pair[1];
      if (replaced.length >= minStem) {
        return replaced;
      }
    }
  }
  return trimmed;
}

function applyStemRules(rawWord, rules, profile) {
  const r = rules && typeof rules === 'object' ? rules : {};
  const cleaned = extractContentWord(rawWord, r, profile);
  if (!cleaned) return '';

  const { text: rawNormalized, useNfkc } = normalizeForStem(cleaned, r, profile);
  if (!rawNormalized) return '';

  const normalized = applyReplacements(rawNormalized, r.pre_replacements);

  const preserveWords = Array.isArray(r.preserve_words) ? r.preserve_words : [];
  if (preserveWords.includes(normalized)) return normalized;

  const profileMinStem = intRule(profile?.min_stem_length, 0);
  const fallbackMinStem = profileMinStem >= 1 ? profileMinStem : minStemLength();
  const minStem = intRule(r.min_stem, fallbackMinStem);

  let text = stripProclitics(normalized, r, minStem);
  text = stripPreSuffixes(text, r);

  let irregular = lookupIrregular(text, r);
  if (irregular !== null) return irregular;

  const minWordForSuffix = intRule(r.min_word_len_for_suffix, minStem + 1);
  const maxLen = intRule(r.max_len, useNfkc ? 0 : 6);

  const { trimmed, stripped } = stripSuffixes(text, r, profile, minStem, minWordForSuffix);
  let adjusted = stripped ? applyPostSuffixReplacements(trimmed, r, minStem) : text;

  let affixStripped = false;
  if (!isPrefixPreserved(text, r) && !isPrefixPreserved(adjusted, r)) {
    const bareMin = intRule(r.min_bare_proclitic_stem, minStem);
    const bareRes = stripListedPrefix(adjusted, r.bare_proclitics, bareMin);
    adjusted = bareRes.text;
    if (bareRes.stripped) {
      irregular = lookupIrregular(adjusted, r);
      if (irregular !== null) return irregular;
    } else {
      const infixRes = stripInfixes(adjusted, r, minStem);
      if (infixRes.stripped) {
        adjusted = infixRes.text;
        affixStripped = true;
      } else {
        const prefixMin = intRule(r.min_prefix_stem, minStem);
        const prefixRes = stripListedPrefix(adjusted, r.strip_prefixes, prefixMin);
        adjusted = prefixRes.text;
        affixStripped = prefixRes.stripped;
      }
      if (affixStripped) {
        irregular = lookupIrregular(adjusted, r);
        if (irregular !== null) return irregular;
      }
    }
  }

  if (!stripped && affixStripped) {
    const matched = matchSuffix(
      adjusted,
      r.prefix_strip_suffixes,
      (candidate) => candidate.length >= minStem,
    );
    if (matched) {
      adjusted = applyPostSuffixReplacements(matched.candidate, r, minStem);
    }
  }

  const out = applyReplacements(adjusted, r.replacements);
  return maxLen > 0 ? out.slice(0, maxLen) : out;
}

export function stemWord(word, pair = getLanguagePair()) {
  const raw = String(word || '').trim();
  if (!raw) return '';
  const target = (pair || getLanguagePair()).target;
  return applyStemRules(raw, target.stem_rules, target);
}

export function isTargetStopword(word, pair = getLanguagePair()) {
  const p = pair || getLanguagePair();
  const folded = foldForCompare(word, p);
  if (!folded) return true;
  return getTargetStopwordSet(p).has(folded);
}
