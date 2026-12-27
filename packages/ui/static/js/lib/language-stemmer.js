import { fold } from './dom.js';
import { getLanguagePair, minStemLength } from './language-state.js';
import { TRIM_PUNCT_RE, foldForCompare, getTargetStopwordSet } from './language-tokenize.js';

const CONTENT_WORD_SPLIT_RE = /[\s/,(]+/;
const KANJI_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbf\u3005]/;
const TOKEN_PATTERN_CACHE = new Map();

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
  const useNfkc = rules.normalize === 'nfkc'
    || profile.script === 'cjk'
    || profile.script === 'kana'
    || profile.script === 'hangul';
  const text = useNfkc
    ? cleaned.normalize('NFKC').toLowerCase()
    : fold(cleaned).replace(/’/g, "'");
  return { text, useNfkc };
}

function stripProclitics(text, rules) {
  const proclitics = Array.isArray(rules.strip_proclitics) ? rules.strip_proclitics : [];
  for (const prefix of proclitics) {
    if (prefix && text.startsWith(prefix) && text.length > prefix.length) {
      return text.slice(prefix.length);
    }
  }
  return text;
}

function stripPreSuffixes(text, rules) {
  const preSuffixes = Array.isArray(rules.pre_suffixes) ? rules.pre_suffixes : [];
  const preMinLen = Number(rules.pre_suffix_min_len) || 7;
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

function stripHangulSuffixes(text, rules) {
  if (text.length <= 1) return { trimmed: text, stripped: false };
  const verbEndings = Array.isArray(rules.verb_endings)
    ? rules.verb_endings
    : (Array.isArray(rules.suffixes) ? rules.suffixes : []);
  const dictEnding = typeof rules.dictionary_ending === 'string' && rules.dictionary_ending
    ? rules.dictionary_ending
    : '';
  const compoundParticles = Array.isArray(rules.compound_particles) ? rules.compound_particles : [];
  const contractedEndings = rules.contracted_endings
    && typeof rules.contracted_endings === 'object'
    && !Array.isArray(rules.contracted_endings)
    ? rules.contracted_endings
    : null;

  for (const ending of verbEndings) {
    if (ending && text.endsWith(ending)) {
      const candidate = text.slice(0, -ending.length);
      if (candidate.length >= 1 && (ending.length >= 2 || candidate.length >= 2)) {
        if (
          contractedEndings
          && Object.prototype.hasOwnProperty.call(contractedEndings, ending)
          && !hasHangulJongseong(candidate[candidate.length - 1])
        ) {
          return { trimmed: `${candidate}${contractedEndings[ending]}`, stripped: true };
        }
        return { trimmed: candidate, stripped: true };
      }
    }
  }

  if (dictEnding && text.endsWith(dictEnding)) {
    const candidate = text.slice(0, -dictEnding.length);
    if (candidate.length >= 2 || (candidate.length === 1 && hasHangulJongseong(candidate[0]))) {
      return { trimmed: candidate, stripped: true };
    }
  }

  const minCompoundStem = Number.isFinite(Number(rules.min_compound_particle_stem))
    ? Number(rules.min_compound_particle_stem)
    : 2;
  if (text.length >= 3) {
    for (const particle of compoundParticles) {
      if (particle && text.endsWith(particle)) {
        const candidate = text.slice(0, -particle.length);
        if (candidate.length >= minCompoundStem) {
          return { trimmed: candidate, stripped: true };
        }
      }
    }
  }

  const singleParticles = Array.isArray(rules.single_char_suffixes) ? rules.single_char_suffixes : [];
  for (const particle of singleParticles) {
    if (particle && text.endsWith(particle)) {
      const candidate = text.slice(0, -particle.length);
      if (candidate.length >= 1) {
        return { trimmed: candidate, stripped: true };
      }
    }
  }

  return { trimmed: text, stripped: false };
}

function stripKanaSuffixes(text, rules) {
  if (text.length <= 1) return { trimmed: text, stripped: false };
  const suffixes = Array.isArray(rules.suffixes) ? rules.suffixes : [];
  if (!suffixes.length) return { trimmed: text, stripped: false };

  const godanIRow = typeof rules.godan_i_row === 'string' ? rules.godan_i_row : '';
  const godanARow = typeof rules.godan_a_row === 'string' ? rules.godan_a_row : '';
  const godanISuffixes = new Set(Array.isArray(rules.godan_i_suffixes) ? rules.godan_i_suffixes : []);
  const godanASuffixes = new Set(Array.isArray(rules.godan_a_suffixes) ? rules.godan_a_suffixes : []);
  const godanARequired = new Set(Array.isArray(rules.godan_a_required_suffixes) ? rules.godan_a_required_suffixes : []);

  for (const suffix of suffixes) {
    if (suffix && text.endsWith(suffix)) {
      const candidate = text.slice(0, -suffix.length);
      if (!(candidate && (KANJI_CHAR_RE.test(candidate) || candidate.length >= 2))) {
        continue;
      }
      let rows = '';
      if (godanISuffixes.has(suffix)) rows += godanIRow;
      if (godanASuffixes.has(suffix)) rows += godanARow;
      if (rows && candidate.length >= 2 && rows.includes(candidate[candidate.length - 1])) {
        const trimmed = candidate.slice(0, -1);
        if (KANJI_CHAR_RE.test(trimmed) || (suffix.length >= 2 && trimmed.length >= 2)) {
          return { trimmed, stripped: true };
        }
      }
      if (godanARequired.has(suffix)) {
        continue;
      }
      return { trimmed: candidate, stripped: true };
    }
  }
  return { trimmed: text, stripped: false };
}

function stripSuffixes(text, rules, profile, minStem, minWordForSuffix) {
  if (profile.script === 'hangul') {
    return stripHangulSuffixes(text, rules);
  }
  if (profile.script === 'kana') {
    return stripKanaSuffixes(text, rules);
  }

  const suffixes = Array.isArray(rules.suffixes) ? rules.suffixes : [];
  if (suffixes.length && text.length >= minWordForSuffix) {
    for (const suffix of suffixes) {
      if (suffix && text.endsWith(suffix)) {
        const candidate = text.slice(0, -suffix.length);
        if (candidate.length >= minStem) {
          return { trimmed: candidate, stripped: true };
        }
      }
    }
  }

  if (Array.isArray(rules.single_char_suffixes) && rules.single_char_suffixes.length) {
    const minSingle = Number.isFinite(Number(rules.min_single_char_stem)) ? Number(rules.min_single_char_stem) : 1;
    for (const suffix of rules.single_char_suffixes) {
      if (suffix && text.endsWith(suffix)) {
        const candidate = text.slice(0, -suffix.length);
        if (candidate.length >= minSingle) {
          return { trimmed: candidate, stripped: true };
        }
      }
    }
  }

  return { trimmed: text, stripped: false };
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

function applyStemReplacements(text, rules, maxLen) {
  let out = text;
  const replacements = Array.isArray(rules.replacements) ? rules.replacements : [];
  for (const pair of replacements) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0]) {
      out = out.split(pair[0]).join(pair[1]);
    }
  }
  return maxLen > 0 ? out.slice(0, maxLen) : out;
}

function applyPreReplacements(text, rules) {
  let out = text;
  const replacements = Array.isArray(rules.pre_replacements) ? rules.pre_replacements : [];
  for (const pair of replacements) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0]) {
      out = out.split(pair[0]).join(pair[1]);
    }
  }
  return out;
}

function applyStemRules(rawWord, rules, profile) {
  const r = rules && typeof rules === 'object' ? rules : {};
  const cleaned = extractContentWord(rawWord, r, profile);
  if (!cleaned) return '';

  const { text: rawNormalized, useNfkc } = normalizeForStem(cleaned, r, profile);
  if (!rawNormalized) return '';

  const normalized = applyPreReplacements(rawNormalized, r);

  const preserveWords = Array.isArray(r.preserve_words) ? r.preserve_words : [];
  if (preserveWords.includes(normalized)) return normalized;

  let text = stripProclitics(normalized, r);
  text = stripPreSuffixes(text, r);

  const irregular = lookupIrregular(text, r);
  if (irregular !== null) return irregular;

  const profileMinStem = Number(profile?.min_stem_length);
  const fallbackMinStem = Number.isFinite(profileMinStem) && profileMinStem >= 1 ? profileMinStem : minStemLength();
  const minStem = Number.isFinite(Number(r.min_stem)) ? Number(r.min_stem) : fallbackMinStem;
  const minWordForSuffix = Number.isFinite(Number(r.min_word_len_for_suffix))
    ? Number(r.min_word_len_for_suffix)
    : (minStem + 1);
  const maxLen = Number.isFinite(Number(r.max_len)) ? Number(r.max_len) : (useNfkc ? 0 : 6);

  const { trimmed, stripped } = stripSuffixes(text, r, profile, minStem, minWordForSuffix);
  const adjusted = stripped ? applyPostSuffixReplacements(trimmed, r, minStem) : text;
  return applyStemReplacements(adjusted, r, maxLen);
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
