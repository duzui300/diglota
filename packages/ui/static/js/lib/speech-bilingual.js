/**
 * Bilingual snippet playback and script-boundary run inference, built on top
 * of lib/bilingual-runs.js and lib/speech-transport.js.
 */

import { CLOSING_PUNCT_RE, OPENING_PUNCT_RE, PUNCT_ONLY_RE, joinRunText } from './bilingual-runs.js';
import { escapeRegExp } from './dom.js';
import { foldOrthography, foldOrthographyWithMap } from './language-orthography.js';
import { foldForCompare, getTargetStopwordSet } from './language-tokenize.js';
import { toast } from './toast.js';
import {
  bumpSpeakSeq,
  cancelActiveSpeech,
  formatSpeechErrorMessage,
  getSpeakSeq,
  getSpeechPair,
  isNeuralRoleSupported,
  resolveSpeakRole,
  speakViaWebSpeech,
} from './speech-engine.js';
import { speakWithFallback } from './speech-transport.js';

export { joinRunText };

const SCRIPT_SEGMENT_RE = /(?:[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Cyrillic}\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Greek}]\p{M}*)+|(?:[^\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Cyrillic}\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Greek}\p{M}]\p{M}*)+|\p{M}+/gu;

let defaultRateGetter = () => 1.0;
let preparePlaybackHook = () => {};

export function registerSnippetHooks({ getDefaultRate = null, preparePlayback = null } = {}) {
  if (typeof getDefaultRate === 'function') defaultRateGetter = getDefaultRate;
  if (typeof preparePlayback === 'function') preparePlaybackHook = preparePlayback;
}

export function normalizeBilingualRuns(runs, pair = getSpeechPair()) {
  if (!Array.isArray(runs) || !runs.length) return [];
  const out = [];
  for (const item of runs) {
    if (!item || typeof item !== 'object') continue;
    const role = item.role === 'base' ? 'base' : item.role === 'target' ? 'target' : null;
    const text = String(item.text || '').trim();
    if (!role || !text || PUNCT_ONLY_RE.test(text)) continue;
    const last = out[out.length - 1];
    if (last && last.role === role) {
      last.text = joinRunText(last.text, text, role, pair);
    } else {
      out.push({ role, text });
    }
  }
  return out;
}

function splitRunsByScriptBoundary(cleaned, effectivePair) {
  const tokens = cleaned.match(SCRIPT_SEGMENT_RE) || [cleaned];
  const runs = [];
  for (const part of tokens) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    if (PUNCT_ONLY_RE.test(trimmed)) {
      const last = runs[runs.length - 1];
      if (last) last.text = joinRunText(last.text, trimmed, last.role, effectivePair);
      continue;
    }
    const role = resolveSpeakRole(trimmed, 'auto', effectivePair);
    const last = runs[runs.length - 1];
    if (last && last.role === role) {
      last.text = joinRunText(last.text, trimmed, role, effectivePair);
    } else {
      runs.push({ role, text: trimmed });
    }
  }
  return runs;
}

const SPACED_CLEAN_PUNCT_RE = /[.,;:!?¡¿؟؛،।॥"“”]/g;
const EDGE_APOSTROPHE_RE = /^['\u2018\u2019\u02BC]+|['\u2018\u2019\u02BC]+$/g;
const FOLDED_WORD_TOKEN_RE = /[\p{L}\p{N}]+(?:'[\p{L}\p{N}]+)*/gu;
const PHRASE_BREAK_RE = /[.!?。！？؟؛।॥]/;
const LEADING_ATTACH_CLOSING_RE = /^([.,!?;:)\]}”’»"'。、！？）」』】）…؟؛،।॥]+)(?=\s|$)/;
const TRAILING_ATTACH_OPENING_RE = /(?:^|\s)([([{“‘«"'（「『【（¡¿]+)$/;

function cleanSpacedWord(word) {
  return String(word ?? '')
    .replace(SPACED_CLEAN_PUNCT_RE, '')
    .replace(EDGE_APOSTROPHE_RE, '');
}

function getStemMatchConfig(pair) {
  const rules = pair?.target?.stem_rules || {};
  const rawProclitics = Array.isArray(rules.strip_proclitics) ? rules.strip_proclitics : [];
  const proclitics = rawProclitics
    .map((p) => foldOrthography(p, pair))
    .filter(Boolean);
  const rawPreserve = Array.isArray(rules.preserve_words) ? rules.preserve_words : [];
  const preserveWords = new Set(rawPreserve.map((w) => foldOrthography(w, pair)).filter(Boolean));
  const minStem = Number.isFinite(Number(rules.min_stem)) && Number(rules.min_stem) > 0
    ? Number(rules.min_stem)
    : (Number.isFinite(Number(pair?.target?.min_stem_length)) && Number(pair.target.min_stem_length) > 0
      ? Number(pair.target.min_stem_length)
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

function findExactSpacedTermSpans(map, targetTerm, pair) {
  const trimmedTerm = cleanSpacedWord(targetTerm).trim();
  if (!trimmedTerm) return [];
  const foldedParts = trimmedTerm.split(/\s+/).map((part) => foldOrthography(part, pair)).filter(Boolean);
  if (!foldedParts.length) return [];
  const exactTermPattern = new RegExp(
    `(?<![\\p{L}\\p{N}])(?<![\\p{L}\\p{N}]')(${foldedParts.map(escapeRegExp).join('\\s+')})(?![\\p{L}\\p{N}])(?!'[\\p{L}\\p{N}])`,
    'gu',
  );
  const spans = [];
  for (const match of map.folded.matchAll(exactTermPattern)) {
    const span = rawSpanFromFolded(map, match.index, match.index + match[1].length);
    if (span) spans.push(span);
  }
  return spans;
}

function findSpacedPhraseSpans(map, tokens, content, pair, config) {
  const first = foldOrthography(content[0], pair);
  const last = foldOrthography(content[content.length - 1], pair);
  if (!first || !last) return [];
  const spans = [];
  for (let i = 0; i < tokens.length; i += 1) {
    const t1 = tokens[i];
    if (!tokenMatchesEndpoint(t1.text, first, config)) continue;
    for (let j = i + 1; j < tokens.length; j += 1) {
      const t2 = tokens[j];
      const gap = map.folded.slice(t1.end, t2.start);
      if (gap.length > 42 || PHRASE_BREAK_RE.test(gap)) break;
      if (tokenMatchesEndpoint(t2.text, last, config)) {
        const span = rawSpanFromFolded(map, t1.start, t2.end);
        if (span) {
          spans.push(span);
          i = j;
        }
        break;
      }
    }
  }
  return spans;
}

function findSpacedCandidateSpans(map, tokens, candidates, pair, config) {
  for (const candidate of candidates) {
    const foldedCand = foldOrthography(candidate, pair);
    if (!foldedCand) continue;
    const strippedCand = stripProclitic(foldedCand, config);

    const exactSpans = [];
    for (const tok of tokens) {
      if (tok.text === foldedCand) {
        const span = rawSpanFromFolded(map, tok.start, tok.end);
        if (span) exactSpans.push(span);
      }
    }
    if (exactSpans.length) return exactSpans;

    if (config.proclitics.length) {
      const procSpans = [];
      for (const tok of tokens) {
        const strippedTok = stripProclitic(tok.text, config);
        if (strippedTok === foldedCand || tok.text === strippedCand || strippedTok === strippedCand) {
          const span = rawSpanFromFolded(map, tok.start, tok.end);
          if (span) procSpans.push(span);
        }
      }
      if (procSpans.length) return procSpans;
    }

    if (foldedCand.length < 4 && strippedCand.length < 4) continue;
    const head = foldedCand.length >= 4 ? foldedCand.slice(0, Math.max(4, foldedCand.length - 2)) : null;
    const strippedHead = strippedCand !== foldedCand && strippedCand.length >= 4
      ? strippedCand.slice(0, Math.max(4, strippedCand.length - 2))
      : null;
    const stemSpans = [];
    for (const tok of tokens) {
      const strippedTok = stripProclitic(tok.text, config);
      if (
        (head && (tok.text.startsWith(head) || strippedTok.startsWith(head)))
        || (strippedHead && (tok.text.startsWith(strippedHead) || strippedTok.startsWith(strippedHead)))
      ) {
        const span = rawSpanFromFolded(map, tok.start, tok.end);
        if (span) stemSpans.push(span);
      }
    }
    if (stemSpans.length) return stemSpans;
  }
  return [];
}

function findStemOrPhraseSpacedSpans(map, targetTerm, pair) {
  const config = getStemMatchConfig(pair);
  const tokens = scanFoldedTokens(map.folded);
  const words = targetTerm.split(/[\s/,(]+/).map(cleanSpacedWord).filter(Boolean);
  if (!words.length) return [];
  const stopwords = getTargetStopwordSet(pair);
  const content = words.filter((w) => w.length >= 2 && !stopwords.has(foldForCompare(w, pair)));

  if (content.length >= 2) {
    const phraseSpans = findSpacedPhraseSpans(map, tokens, content, pair, config);
    if (phraseSpans.length) return phraseSpans;
  }

  const candidates = content.length ? content : [...words].sort((a, b) => b.length - a.length);
  return findSpacedCandidateSpans(map, tokens, candidates, pair, config);
}

function findSameScriptTermSpans(cleaned, { term = '', lemma = '' }, pair) {
  const rawCandidates = [term, lemma]
    .map((value) => String(value ?? '').trim())
    .filter(Boolean);
  const uniqueCandidates = [];
  for (const cand of rawCandidates) {
    if (!uniqueCandidates.includes(cand)) uniqueCandidates.push(cand);
  }
  if (!uniqueCandidates.length) return [];

  const map = foldOrthographyWithMap(cleaned, pair);
  for (const cand of uniqueCandidates) {
    const exact = findExactSpacedTermSpans(map, cand, pair);
    if (exact.length) return exact;
  }
  for (const cand of uniqueCandidates) {
    const fallback = findStemOrPhraseSpacedSpans(map, cand, pair);
    if (fallback.length) return fallback;
  }
  return [];
}

function appendToRuns(runs, role, text, pair) {
  const last = runs[runs.length - 1];
  if (last && last.role === role) {
    last.text = joinRunText(last.text, text, role, pair);
  } else {
    runs.push({ role, text });
  }
}

function attachClosingPunct(runs, punct, pair) {
  const last = runs[runs.length - 1];
  if (!last) return false;
  last.text = CLOSING_PUNCT_RE.test(punct)
    ? joinRunText(last.text, punct, last.role, pair)
    : `${last.text}${punct}`;
  return true;
}

function splitRunsByTermAnchor(cleaned, { term = '', lemma = '' }, effectivePair) {
  const spans = findSameScriptTermSpans(cleaned, { term, lemma }, effectivePair);
  if (!spans.length) return [];

  const runs = [];
  let pendingLeading = '';
  let cursor = 0;

  for (const span of spans) {
    if (span.start < cursor) continue;
    let before = cleaned.slice(cursor, span.start);

    if (before && cursor > 0) {
      const closingMatch = LEADING_ATTACH_CLOSING_RE.exec(before);
      if (closingMatch && attachClosingPunct(runs, closingMatch[1], effectivePair)) {
        before = before.slice(closingMatch[1].length);
      }
    }

    if (before) {
      const trimmedBefore = before.trim();
      if (trimmedBefore) {
        if (PUNCT_ONLY_RE.test(trimmedBefore)) {
          if (runs.length && !OPENING_PUNCT_RE.test(trimmedBefore) && !/["']$/.test(trimmedBefore)) {
            attachClosingPunct(runs, trimmedBefore, effectivePair);
          } else {
            pendingLeading = pendingLeading ? `${pendingLeading}${trimmedBefore}` : trimmedBefore;
          }
        } else {
          let beforeBody = before;
          const openingMatch = TRAILING_ATTACH_OPENING_RE.exec(beforeBody);
          if (openingMatch) {
            const opening = openingMatch[1];
            pendingLeading = pendingLeading ? `${pendingLeading}${opening}` : opening;
            beforeBody = beforeBody.slice(0, beforeBody.length - opening.length);
          }
          const segmentText = beforeBody.trim();
          if (segmentText) {
            const role = resolveSpeakRole(segmentText, 'auto', effectivePair);
            appendToRuns(runs, role, segmentText, effectivePair);
          }
        }
      }
    }

    let matchedText = cleaned.slice(span.start, span.end).trim();
    if (matchedText) {
      if (pendingLeading) {
        matchedText = OPENING_PUNCT_RE.test(pendingLeading)
          ? joinRunText(pendingLeading, matchedText, 'target', effectivePair)
          : `${pendingLeading}${matchedText}`;
        pendingLeading = '';
      }
      appendToRuns(runs, 'target', matchedText, effectivePair);
    }

    cursor = span.end;
  }

  let tail = cleaned.slice(cursor);
  if (tail && cursor > 0) {
    const closingMatch = LEADING_ATTACH_CLOSING_RE.exec(tail);
    if (closingMatch && attachClosingPunct(runs, closingMatch[1], effectivePair)) {
      tail = tail.slice(closingMatch[1].length);
    }
  }
  const trimmedTail = tail.trim();
  if (trimmedTail) {
    if (PUNCT_ONLY_RE.test(trimmedTail)) {
      attachClosingPunct(runs, trimmedTail, effectivePair);
    } else {
      const role = resolveSpeakRole(trimmedTail, 'auto', effectivePair);
      appendToRuns(runs, role, trimmedTail, effectivePair);
    }
  }

  return runs;
}

export function inferBilingualRuns(text, { term = '', lemma = '', pair = null } = {}) {
  const cleaned = String(text ?? '').trim();
  if (!cleaned) return [];
  const effectivePair = pair || getSpeechPair();
  const baseScript = effectivePair?.base?.script || 'latin';
  const targetScript = effectivePair?.target?.script || 'latin';

  if (baseScript !== targetScript) {
    const scriptRuns = splitRunsByScriptBoundary(cleaned, effectivePair);
    if (scriptRuns.length) return scriptRuns;
  } else if (String(term ?? '').trim() || String(lemma ?? '').trim()) {
    const termRuns = splitRunsByTermAnchor(cleaned, { term, lemma }, effectivePair);
    if (termRuns.length) return termRuns;
  }

  return [{ role: resolveSpeakRole(cleaned, 'target', effectivePair), text: cleaned }];
}

function normalizeSpeechCompareText(value) {
  return String(value ?? '')
    .normalize('NFKC')
    .replace(/[\p{P}\p{S}\s]+/gu, '')
    .toLowerCase();
}

function runsMatchText(normalizedRuns, text) {
  if (!normalizedRuns.length) return false;
  const targetNorm = normalizeSpeechCompareText(text);
  if (!targetNorm) return true;
  const runsNorm = normalizeSpeechCompareText(normalizedRuns.map((run) => run.text).join(''));
  return Boolean(runsNorm) && runsNorm === targetNorm;
}

export function speak(text, roleOrOptions = 'target') {
  const cleaned = String(text ?? '').trim();
  if (!cleaned) return;

  const opts = typeof roleOrOptions === 'string'
    ? { role: roleOrOptions }
    : (roleOrOptions && typeof roleOrOptions === 'object' ? roleOrOptions : {});
  const pair = opts.pair || getSpeechPair();
  const role = resolveSpeakRole(cleaned, opts.role || 'target', pair);
  const rate = Number.isFinite(Number(opts.rate)) ? Number(opts.rate) : defaultRateGetter();

  preparePlaybackHook();

  const mySeq = bumpSpeakSeq();
  const isValid = () => getSpeakSeq() === mySeq;

  const webSpeechOpts = {
    voiceOverride: opts.voiceOverride,
    pair,
    onStart: opts.onStart,
    onEnd: opts.onEnd,
    onError: opts.onError,
    onNotifyError: (msg) => toast(msg, 'err'),
    onMissingVoice: (msg) => toast(msg),
    startupTimeoutMs: opts.startupTimeoutMs,
    silentOnAutoplayBlock: Boolean(opts.silentOnAutoplayBlock),
  };

  const allowNeural = opts.provider !== 'browser' && isNeuralRoleSupported(role, pair);
  if (allowNeural) {
    speakWithFallback({
      text: cleaned,
      role,
      rate,
      pair,
      slot: 'snippet',
      isValid,
      allowNeural: true,
      cancelBeforeNeural: true,
      webSpeechOpts,
      useChunkedWebSpeech: false,
    }).then((res) => {
      if (!isValid() || !res || res.status !== 'autoplay-blocked') return;
      if (!opts.silentOnAutoplayBlock) {
        const msg = formatSpeechErrorMessage('not-allowed');
        toast(msg, 'err');
        opts.onError?.('not-allowed', msg);
      }
    });
    return;
  }

  speakViaWebSpeech(cleaned, role, rate, isValid, webSpeechOpts);
}

function handleBilingualRunOutcome(res, silentOnAutoplayBlock) {
  if (!res || res.status === 'canceled') return false;
  if (res.status === 'autoplay-blocked') {
    if (!silentOnAutoplayBlock) {
      toast(formatSpeechErrorMessage('not-allowed'), 'err');
    }
    return false;
  }
  if (res.status === 'error' || res.status === 'timeout') {
    const detail = res.error || (res.status === 'timeout' ? 'startup-timeout' : 'synthesis-failed');
    if (!(silentOnAutoplayBlock && detail === 'not-allowed')) {
      toast(formatSpeechErrorMessage(detail), 'err');
    }
    return false;
  }
  return true;
}

export async function speakBilingualText(
  text,
  {
    runs = null,
    term = '',
    lemma = '',
    pair = null,
    rate = null,
    provider = null,
    silentOnAutoplayBlock = false,
  } = {},
) {
  const cleaned = String(text ?? '').trim();
  const effectivePair = pair || getSpeechPair();
  const normalizedRuns = normalizeBilingualRuns(runs, effectivePair);
  const plan = runsMatchText(normalizedRuns, cleaned)
    ? normalizedRuns
    : inferBilingualRuns(cleaned, { term, lemma, pair: effectivePair });
  if (!plan.length) return;

  const effectiveRate = Number.isFinite(Number(rate)) ? Number(rate) : defaultRateGetter();

  preparePlaybackHook();

  const mySeq = bumpSpeakSeq();
  const isValid = () => getSpeakSeq() === mySeq;
  cancelActiveSpeech();

  for (let i = 0; i < plan.length; i += 1) {
    if (!isValid()) return;
    const run = plan[i];
    const role = run.role === 'base' ? 'base' : 'target';
    const res = await speakWithFallback({
      text: run.text,
      role,
      rate: effectiveRate,
      pair: effectivePair,
      slot: 'snippet',
      isValid,
      allowNeural: provider !== 'browser',
      needsCancel: i === 0,
      useChunkedWebSpeech: true,
    });
    if (!isValid() || !handleBilingualRunOutcome(res, silentOnAutoplayBlock)) return;
  }
}
