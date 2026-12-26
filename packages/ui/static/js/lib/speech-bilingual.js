/**
 * Bilingual snippet playback and script-boundary run inference, built on top
 * of lib/bilingual-runs.js and lib/speech-transport.js.
 */

import { PUNCT_ONLY_RE, joinRunText } from './bilingual-runs.js';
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

const SCRIPT_SEGMENT_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Cyrillic}\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Greek}]+|[^\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Cyrillic}\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Greek}]+/gu;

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

function splitRunsByTermMatch(cleaned, term) {
  const cleanTerm = String(term || '').trim();
  if (!cleanTerm || cleanTerm.length >= cleaned.length) return [];
  const idx = cleaned.toLowerCase().indexOf(cleanTerm.toLowerCase());
  if (idx < 0) return [];
  const runs = [];
  const before = cleaned.slice(0, idx).trim();
  const matched = cleaned.slice(idx, idx + cleanTerm.length).trim();
  const after = cleaned.slice(idx + cleanTerm.length).trim();
  if (before && !PUNCT_ONLY_RE.test(before)) runs.push({ role: 'base', text: before });
  if (matched) runs.push({ role: 'target', text: matched });
  if (after && !PUNCT_ONLY_RE.test(after)) runs.push({ role: 'base', text: after });
  return runs;
}

export function inferBilingualRuns(text, { term = '', pair = null } = {}) {
  const cleaned = String(text ?? '').trim();
  if (!cleaned) return [];
  const effectivePair = pair || getSpeechPair();
  const baseScript = effectivePair?.base?.script || 'latin';
  const targetScript = effectivePair?.target?.script || 'latin';

  if (baseScript !== targetScript) {
    const scriptRuns = splitRunsByScriptBoundary(cleaned, effectivePair);
    if (scriptRuns.length) return scriptRuns;
  }

  const termRuns = splitRunsByTermMatch(cleaned, term);
  if (termRuns.length) return termRuns;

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
    : inferBilingualRuns(cleaned, { term, pair: effectivePair });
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
