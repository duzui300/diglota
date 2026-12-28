import { escapeHtml, escapeRegExp } from './dom.js';
import { baseDirection, getLanguagePair, targetDirection, targetTextAttrs } from './language-state.js';
import {
  TRIM_PUNCT_RE,
  foldForCompare,
  getTargetStopwordSet,
  hasNonSpacedOrHangul,
  tokenizeWords,
} from './language-tokenize.js';

const SPACED_CLEAN_PUNCT_RE = /[.,;:!?¡¿؟؛،।॥"“”]/g;
const COMBINING_MARK_RE = /^\p{M}$/u;
const STRIP_COMBINING_RE = /\p{M}/gu;
const FOLDED_WORD_TOKEN_RE = /[\p{L}\p{N}]+/gu;
const PHRASE_BREAK_RE = /[.!?。！？؟؛।॥]/;

function cleanSpacedWord(word) {
  return word.replace(SPACED_CLEAN_PUNCT_RE, '');
}

function foldCharUnit(text) {
  return String(text ?? '').toLowerCase().normalize('NFD').replace(STRIP_COMBINING_RE, '');
}

function getPreReplacements(active) {
  const raw = active?.target?.stem_rules?.pre_replacements;
  if (!Array.isArray(raw) || !raw.length) return [];
  const out = [];
  for (const pair of raw) {
    if (!Array.isArray(pair) || pair.length !== 2) continue;
    const from = foldCharUnit(pair[0]);
    const to = foldCharUnit(pair[1]);
    if (from && from !== to) out.push([from, to]);
  }
  return out;
}

function applyMappedReplacements(folded, starts, ends, replacements) {
  let curFolded = folded;
  let curStarts = starts;
  let curEnds = ends;

  for (const [from, to] of replacements) {
    if (!curFolded.includes(from)) continue;
    let nextFolded = '';
    const nextStarts = [];
    const nextEnds = [];
    let i = 0;
    while (i < curFolded.length) {
      const idx = curFolded.indexOf(from, i);
      if (idx === -1) {
        nextFolded += curFolded.slice(i);
        for (let k = i; k < curFolded.length; k += 1) {
          nextStarts.push(curStarts[k]);
          nextEnds.push(curEnds[k]);
        }
        break;
      }
      if (idx > i) {
        nextFolded += curFolded.slice(i, idx);
        for (let k = i; k < idx; k += 1) {
          nextStarts.push(curStarts[k]);
          nextEnds.push(curEnds[k]);
        }
      }
      const spanStart = curStarts[idx];
      const spanEnd = curEnds[idx + from.length - 1];
      nextFolded += to;
      for (let k = 0; k < to.length; k += 1) {
        nextStarts.push(spanStart);
        nextEnds.push(spanEnd);
      }
      i = idx + from.length;
    }
    curFolded = nextFolded;
    curStarts = nextStarts;
    curEnds = nextEnds;
  }

  return { folded: curFolded, starts: curStarts, ends: curEnds };
}

function foldWithMap(raw, active) {
  const source = String(raw ?? '');
  let folded = '';
  const starts = [];
  const ends = [];

  for (let i = 0; i < source.length;) {
    const cp = source.codePointAt(i);
    const chLen = cp > 0xffff ? 2 : 1;
    const ch = source.slice(i, i + chLen);
    if (COMBINING_MARK_RE.test(ch)) {
      i += chLen;
      continue;
    }
    let end = i + chLen;
    while (end < source.length) {
      const nextCp = source.codePointAt(end);
      const nextLen = nextCp > 0xffff ? 2 : 1;
      if (!COMBINING_MARK_RE.test(source.slice(end, end + nextLen))) break;
      end += nextLen;
    }
    const foldedCh = foldCharUnit(ch);
    for (let k = 0; k < foldedCh.length; k += 1) {
      folded += foldedCh[k];
      starts.push(i);
      ends.push(end);
    }
    i = end;
  }

  const replacements = getPreReplacements(active);
  if (!replacements.length) return { folded, starts, ends };
  return applyMappedReplacements(folded, starts, ends, replacements);
}

function foldTermText(text, active) {
  return foldWithMap(text, active).folded;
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

function blankOutNonSpaced(text, targetTerm) {
  const cleanTerm = targetTerm.replace(TRIM_PUNCT_RE, '');
  if (cleanTerm && text.includes(cleanTerm)) {
    return {
      sentence: text.replace(cleanTerm, '_____'),
      kind: cleanTerm.includes(' ') ? 'phrase' : 'word',
      surface: cleanTerm,
    };
  }
  const tokens = tokenizeWords(targetTerm, 'target');
  if (tokens.length >= 2) {
    const pattern = new RegExp(`(${escapeRegExp(tokens[0])}[^。！？.!?]{0,24}?${escapeRegExp(tokens[tokens.length - 1])})`, 'u');
    const match = pattern.exec(text);
    if (match) return { sentence: text.replace(pattern, '_____'), kind: 'phrase', surface: match[1] };
  }
  for (const candidate of tokens) {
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

function blankOutSpacedPhrase(text, map, tokens, content, active, config) {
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
        if (span) return buildBlankResult(text, span, 'phrase');
      }
    }
  }
  return null;
}

function blankOutSpacedCandidate(text, map, tokens, candidates, active, config) {
  for (const candidate of candidates) {
    const foldedCand = foldTermText(candidate, active);
    if (!foldedCand) continue;
    const strippedCand = stripProclitic(foldedCand, config);

    // 1. Exact folded token match.
    for (const tok of tokens) {
      if (tok.text === foldedCand) {
        const span = rawSpanFromFolded(map, tok.start, tok.end);
        if (span) return buildBlankResult(text, span, 'word');
      }
    }

    // 2. Proclitic-stripped exact match (respecting preserve_words and min_stem).
    if (config.proclitics.length) {
      for (const tok of tokens) {
        const strippedTok = stripProclitic(tok.text, config);
        if (strippedTok === foldedCand || tok.text === strippedCand || strippedTok === strippedCand) {
          const span = rawSpanFromFolded(map, tok.start, tok.end);
          if (span) return buildBlankResult(text, span, 'word');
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
        if (span) return buildBlankResult(text, span, 'word');
      }
    }
  }
  return null;
}

function blankOutSpaced(text, targetTerm, active) {
  const map = foldWithMap(text, active);
  const trimmedTerm = cleanSpacedWord(targetTerm).trim();
  if (trimmedTerm) {
    const foldedParts = trimmedTerm.split(/\s+/).map((part) => foldTermText(part, active)).filter(Boolean);
    if (foldedParts.length) {
      const exactTermPattern = new RegExp(
        `(?<![\\p{L}\\p{N}])(${foldedParts.map(escapeRegExp).join('\\s+')})(?![\\p{L}\\p{N}])`,
        'u',
      );
      const exactTermMatch = exactTermPattern.exec(map.folded);
      if (exactTermMatch) {
        const span = rawSpanFromFolded(map, exactTermMatch.index, exactTermMatch.index + exactTermMatch[1].length);
        if (span) {
          return buildBlankResult(text, span, trimmedTerm.includes(' ') ? 'phrase' : 'word');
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
    const phraseResult = blankOutSpacedPhrase(text, map, tokens, content, active, config);
    if (phraseResult) return phraseResult;
  }

  const candidates = content.length ? content : [...words].sort((a, b) => b.length - a.length);
  return blankOutSpacedCandidate(text, map, tokens, candidates, active, config);
}

export function blankOut(sentence, term) {
  const active = getLanguagePair();
  const text = String(sentence ?? '');
  const targetTerm = String(term ?? '').trim();
  if (!text || !targetTerm) return null;

  if (hasNonSpacedOrHangul(active.target, targetTerm)) {
    return blankOutNonSpaced(text, targetTerm);
  }

  return blankOutSpaced(text, targetTerm, active);
}

export function dictionaryForm(card) {
  const lemma = String((card && card.lemma) || '').trim();
  const term = String((card && card.term) || '').trim();
  if (!lemma || !term || foldForCompare(lemma) === foldForCompare(term)) return '';
  const label = String((card && card.pos) || '').toLowerCase() === 'verb' ? 'infinitive' : 'dictionary form';
  return `<div class="form-of">${escapeHtml(label)} <b ${targetTextAttrs()}>${escapeHtml(lemma)}</b></div>`;
}

function findSpacedHighlightSpan(raw, stem, active) {
  const foldedStem = foldTermText(stem, active);
  if (!foldedStem) return null;
  const map = foldWithMap(raw, active);
  const tokens = scanFoldedTokens(map.folded);
  const config = getStemMatchConfig(active);
  const strippedStem = stripProclitic(foldedStem, config);

  // 1. Direct token exact or prefix match.
  for (const tok of tokens) {
    if (tok.text === foldedStem || tok.text.startsWith(foldedStem)) {
      return rawSpanFromFolded(map, tok.start, tok.end);
    }
  }

  // 2. Proclitic-stripped token exact or prefix match (respecting preserve_words).
  if (config.proclitics.length) {
    for (const tok of tokens) {
      const strippedTok = stripProclitic(tok.text, config);
      if (
        strippedTok === foldedStem
        || strippedTok.startsWith(foldedStem)
        || (strippedStem !== foldedStem && (
          tok.text === strippedStem
          || tok.text.startsWith(strippedStem)
          || strippedTok === strippedStem
          || strippedTok.startsWith(strippedStem)
        ))
      ) {
        return rawSpanFromFolded(map, tok.start, tok.end);
      }
    }
  }

  return null;
}

export function highlightIn(sentence, term) {
  const active = getLanguagePair();
  const raw = String(sentence ?? '');
  const head = String(term ?? '').trim().split(/\s+/)[0] || '';
  const stem = head.replace(TRIM_PUNCT_RE, '');
  if (!stem) return escapeHtml(raw);

  let span = null;
  if (hasNonSpacedOrHangul(active.target, stem)) {
    const pattern = new RegExp(`(${escapeRegExp(stem)})`, 'iu');
    const match = pattern.exec(raw);
    if (match) span = { start: match.index, end: match.index + match[0].length };
  } else {
    span = findSpacedHighlightSpan(raw, stem, active);
  }

  if (!span) return escapeHtml(raw);
  const matched = raw.slice(span.start, span.end);
  const needsBdi = targetDirection(active) === 'rtl'
    || baseDirection(active) === 'rtl'
    || /[\u0590-\u08ff\uFB1D-\uFDFF\uFE70-\uFEFF]/.test(raw);
  const highlighted = needsBdi ? `<bdi><b>${escapeHtml(matched)}</b></bdi>` : `<b>${escapeHtml(matched)}</b>`;
  return `${escapeHtml(raw.slice(0, span.start))}${highlighted}${escapeHtml(raw.slice(span.end))}`;
}
