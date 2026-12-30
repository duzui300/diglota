import { escapeHtml, escapeRegExp } from './dom.js';
import { renderInlineAidHtml } from './inline-aid.js';
import { foldOrthography, foldOrthographyWithMap } from './language-orthography.js';
import { baseDirection, getLanguagePair, targetDirection, targetTextAttrs } from './language-state.js';
import {
  KANJI_CHAR_RE,
  TRIM_PUNCT_RE,
  foldForCompare,
  getTargetStopwordSet,
  hasNonSpacedOrHangul,
  tokenizeWords,
} from './language-tokenize.js';

const SPACED_CLEAN_PUNCT_RE = /[.,;:!?¡¿؟؛،।॥"“”]/g;
const EDGE_APOSTROPHE_RE = /^['\u2018\u2019\u02BC]+|['\u2018\u2019\u02BC]+$/g;
const FOLDED_WORD_TOKEN_RE = /[\p{L}\p{N}]+(?:'[\p{L}\p{N}]+)*/gu;
const PHRASE_BREAK_RE = /[.!?。！？؟؛।॥]/;

function cleanSpacedWord(word) {
  return String(word ?? '')
    .replace(SPACED_CLEAN_PUNCT_RE, '')
    .replace(EDGE_APOSTROPHE_RE, '');
}

function foldTermText(text, active) {
  return foldOrthography(text, active);
}

function getStemMatchConfig(active) {
  const rules = active?.target?.stem_rules || {};
  const rawProclitics = Array.isArray(rules.strip_proclitics) ? rules.strip_proclitics : [];
  const proclitics = rawProclitics
    .map((p) => foldTermText(p, active))
    .filter(Boolean);
  const rawPreserve = Array.isArray(rules.preserve_words) ? rules.preserve_words : [];
  const preserveWords = new Set(rawPreserve.map((w) => foldTermText(w, active)).filter(Boolean));
  const minStem = Number.isFinite(Number(rules.min_stem)) && Number(rules.min_stem) > 0
    ? Number(rules.min_stem)
    : (Number.isFinite(Number(active?.target?.min_stem_length)) && Number(active.target.min_stem_length) > 0
      ? Number(active.target.min_stem_length)
      : 3);
  const explicitMinProclitic = Number.isFinite(Number(rules.min_proclitic_stem)) && Number(rules.min_proclitic_stem) > 0
    ? Number(rules.min_proclitic_stem)
    : 0;
  return { proclitics, preserveWords, minStem, explicitMinProclitic };
}

function stripProclitic(foldedWord, config) {
  if (!foldedWord || !config.proclitics.length || config.preserveWords.has(foldedWord)) {
    return foldedWord;
  }
  for (const prefix of config.proclitics) {
    if (!foldedWord.startsWith(prefix)) continue;
    const requiredRem = config.explicitMinProclitic > 0
      ? config.explicitMinProclitic
      : (prefix.endsWith("'") ? 1 : Math.max(1, config.minStem));
    if (foldedWord.length - prefix.length >= requiredRem) {
      return foldedWord.slice(prefix.length);
    }
  }
  return foldedWord;
}

function scanFoldedTokens(folded) {
  const tokens = [];
  FOLDED_WORD_TOKEN_RE.lastIndex = 0;
  for (const match of folded.matchAll(FOLDED_WORD_TOKEN_RE)) {
    tokens.push({
      text: match[0],
      start: match.index,
      end: match.index + match[0].length,
    });
  }
  return tokens;
}

function rawSpanFromFolded(map, start, end) {
  if (start < 0 || end <= start || end > map.ends.length) return null;
  return { start: map.starts[start], end: map.ends[end - 1] };
}

function buildBlankResult(text, span, kind) {
  return {
    sentence: `${text.slice(0, span.start)}_____${text.slice(span.end)}`,
    kind,
    surface: text.slice(span.start, span.end),
  };
}

function blankOutNonSpaced(text, targetTerm, active) {
  const cleanTerm = targetTerm.replace(TRIM_PUNCT_RE, '');
  if (cleanTerm && text.includes(cleanTerm)) {
    return {
      sentence: text.replace(cleanTerm, '_____'),
      kind: cleanTerm.includes(' ') ? 'phrase' : 'word',
      surface: cleanTerm,
    };
  }
  const tokens = tokenizeWords(targetTerm, 'target', active);
  const isMultiToken = tokens.length >= 2;
  if (isMultiToken) {
    const pattern = new RegExp(`(${escapeRegExp(tokens[0])}[^。！？.!?]{0,24}?${escapeRegExp(tokens[tokens.length - 1])})`, 'u');
    const match = pattern.exec(text);
    if (match) return { sentence: text.replace(pattern, '_____'), kind: 'phrase', surface: match[1] };
  }
  const stopwords = getTargetStopwordSet(active);
  const isContiguousPhrase = isMultiToken && !/\s/.test(cleanTerm);
  for (const candidate of tokens) {
    if (candidate.length < 2) continue;
    if (stopwords.has(foldForCompare(candidate, active))) continue;
    if (isContiguousPhrase && !KANJI_CHAR_RE.test(candidate) && candidate.length < 3) continue;
    if (text.includes(candidate)) {
      return { sentence: text.replace(candidate, '_____'), kind: 'word', surface: candidate };
    }
  }
  return null;
}

function tokenMatchesEndpoint(tokText, foldedCand, config) {
  if (!foldedCand) return false;
  if (tokText === foldedCand) return true;
  const strippedTok = stripProclitic(tokText, config);
  const strippedCand = stripProclitic(foldedCand, config);
  if (strippedTok === foldedCand || tokText === strippedCand || strippedTok === strippedCand) {
    return true;
  }
  if (foldedCand.length >= 4) {
    const head = foldedCand.slice(0, Math.max(4, foldedCand.length - 2));
    if (tokText.startsWith(head) || strippedTok.startsWith(head)) return true;
  }
  if (strippedCand !== foldedCand && strippedCand.length >= 4) {
    const strippedHead = strippedCand.slice(0, Math.max(4, strippedCand.length - 2));
    if (tokText.startsWith(strippedHead) || strippedTok.startsWith(strippedHead)) return true;
  }
  return false;
}

function findSpacedPhraseSpan(map, tokens, content, active, config) {
  const first = foldTermText(content[0], active);
  const last = foldTermText(content[content.length - 1], active);
  if (!first || !last) return null;

  for (let i = 0; i < tokens.length; i += 1) {
    const t1 = tokens[i];
    if (!tokenMatchesEndpoint(t1.text, first, config)) continue;
    for (let j = i + 1; j < tokens.length; j += 1) {
      const t2 = tokens[j];
      const gap = map.folded.slice(t1.end, t2.start);
      if (gap.length > 42 || PHRASE_BREAK_RE.test(gap)) break;
      if (tokenMatchesEndpoint(t2.text, last, config)) {
        const span = rawSpanFromFolded(map, t1.start, t2.end);
        if (span) return { span, kind: 'phrase' };
      }
    }
  }
  return null;
}

function findSpacedCandidateSpan(map, tokens, candidates, active, config) {
  for (const candidate of candidates) {
    const foldedCand = foldTermText(candidate, active);
    if (!foldedCand) continue;
    const strippedCand = stripProclitic(foldedCand, config);

    // 1. Exact folded token match.
    for (const tok of tokens) {
      if (tok.text === foldedCand) {
        const span = rawSpanFromFolded(map, tok.start, tok.end);
        if (span) return { span, kind: 'word' };
      }
    }

    // 2. Proclitic-stripped exact match (respecting preserve_words and min_stem).
    if (config.proclitics.length) {
      for (const tok of tokens) {
        const strippedTok = stripProclitic(tok.text, config);
        if (strippedTok === foldedCand || tok.text === strippedCand || strippedTok === strippedCand) {
          const span = rawSpanFromFolded(map, tok.start, tok.end);
          if (span) return { span, kind: 'word' };
        }
      }
    }

    // 3. Stem-prefix match (length >= 4), directly or after proclitic stripping.
    if (foldedCand.length < 4 && strippedCand.length < 4) continue;
    const head = foldedCand.length >= 4 ? foldedCand.slice(0, Math.max(4, foldedCand.length - 2)) : null;
    const strippedHead = strippedCand !== foldedCand && strippedCand.length >= 4
      ? strippedCand.slice(0, Math.max(4, strippedCand.length - 2))
      : null;
    for (const tok of tokens) {
      const strippedTok = stripProclitic(tok.text, config);
      if (
        (head && (tok.text.startsWith(head) || strippedTok.startsWith(head)))
        || (strippedHead && (tok.text.startsWith(strippedHead) || strippedTok.startsWith(strippedHead)))
      ) {
        const span = rawSpanFromFolded(map, tok.start, tok.end);
        if (span) return { span, kind: 'word' };
      }
    }
  }
  return null;
}

function findSpacedTermSpan(text, targetTerm, active) {
  const map = foldOrthographyWithMap(text, active);
  const trimmedTerm = cleanSpacedWord(targetTerm).trim();
  if (trimmedTerm) {
    const foldedParts = trimmedTerm.split(/\s+/).map((part) => foldTermText(part, active)).filter(Boolean);
    if (foldedParts.length) {
      const exactTermPattern = new RegExp(
        `(?<![\\p{L}\\p{N}])(?<![\\p{L}\\p{N}]')(${foldedParts.map(escapeRegExp).join('\\s+')})(?![\\p{L}\\p{N}])(?!'[\\p{L}\\p{N}])`,
        'u',
      );
      const exactTermMatch = exactTermPattern.exec(map.folded);
      if (exactTermMatch) {
        const span = rawSpanFromFolded(map, exactTermMatch.index, exactTermMatch.index + exactTermMatch[1].length);
        if (span) {
          return { span, kind: trimmedTerm.includes(' ') ? 'phrase' : 'word' };
        }
      }
    }
  }

  const config = getStemMatchConfig(active);
  const tokens = scanFoldedTokens(map.folded);
  const words = targetTerm.split(/[\s/,(]+/).map(cleanSpacedWord).filter(Boolean);
  const stopwords = getTargetStopwordSet(active);
  const content = words.filter((w) => w.length >= 2 && !stopwords.has(foldForCompare(w, active)));

  if (content.length >= 2) {
    const phraseMatch = findSpacedPhraseSpan(map, tokens, content, active, config);
    if (phraseMatch) return phraseMatch;
  }

  const candidates = content.length ? content : [...words].sort((a, b) => b.length - a.length);
  return findSpacedCandidateSpan(map, tokens, candidates, active, config);
}

function blankOutSpaced(text, targetTerm, active) {
  const match = findSpacedTermSpan(text, targetTerm, active);
  return match ? buildBlankResult(text, match.span, match.kind) : null;
}

export function blankOut(sentence, term) {
  const active = getLanguagePair();
  const text = String(sentence ?? '');
  const targetTerm = String(term ?? '').trim();
  if (!text || !targetTerm) return null;

  if (hasNonSpacedOrHangul(active.target, targetTerm)) {
    return blankOutNonSpaced(text, targetTerm, active);
  }

  return blankOutSpaced(text, targetTerm, active);
}

export function dictionaryForm(card) {
  const lemma = String((card && card.lemma) || '').trim();
  const term = String((card && card.term) || '').trim();
  if (!lemma || !term || foldForCompare(lemma) === foldForCompare(term)) return '';
  const label = String((card && card.pos) || '').toLowerCase() === 'verb' ? 'infinitive' : 'dictionary form';
  return `<div class="form-of">${escapeHtml(label)} <b ${targetTextAttrs()}>${renderInlineAidHtml(lemma)}</b></div>`;
}

export function highlightIn(sentence, term) {
  const active = getLanguagePair();
  const raw = String(sentence ?? '');
  const targetTerm = String(term ?? '').trim();
  const cleanedTerm = targetTerm.replace(TRIM_PUNCT_RE, '');
  if (!cleanedTerm) return renderInlineAidHtml(raw, active);

  let span = null;
  if (hasNonSpacedOrHangul(active.target, targetTerm)) {
    const pattern = new RegExp(`(${escapeRegExp(cleanedTerm)})`, 'iu');
    const match = pattern.exec(raw);
    if (match) span = { start: match.index, end: match.index + match[0].length };
  } else {
    const match = findSpacedTermSpan(raw, targetTerm, active);
    if (match) span = match.span;
  }

  if (!span) return renderInlineAidHtml(raw, active);
  const matched = raw.slice(span.start, span.end);
  const needsBdi = targetDirection(active) === 'rtl'
    || baseDirection(active) === 'rtl'
    || /[\u0590-\u08ff\uFB1D-\uFDFF\uFE70-\uFEFF]/.test(raw);
  const matchedHtml = renderInlineAidHtml(matched, active);
  const highlighted = needsBdi ? `<bdi><b>${matchedHtml}</b></bdi>` : `<b>${matchedHtml}</b>`;
  return `${renderInlineAidHtml(raw.slice(0, span.start), active)}${highlighted}${renderInlineAidHtml(raw.slice(span.end), active)}`;
}
