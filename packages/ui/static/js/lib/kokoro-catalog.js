/**
 * Static Kokoro in-browser neural TTS model metadata, voice catalog, and pure
 * language/voice compatibility helpers.
 */

export const DEFAULT_BROWSER_NEURAL_MODEL = 'onnx-community/Kokoro-82M-v1.0-ONNX';
export const ESTIMATED_MODEL_SIZE_MB = 86;

export const KOKORO_BROWSER_VOICES = Object.freeze([
  { id: 'af_heart', name: 'Heart (US English)', lang: 'en' },
  { id: 'af_bella', name: 'Bella (US English)', lang: 'en' },
  { id: 'af_nicole', name: 'Nicole (US English)', lang: 'en' },
  { id: 'am_michael', name: 'Michael (US English)', lang: 'en' },
  { id: 'bf_emma', name: 'Emma (UK English)', lang: 'en' },
  { id: 'bm_george', name: 'George (UK English)', lang: 'en' },
  { id: 'ef_dora', name: 'Dora (Spanish)', lang: 'es' },
  { id: 'em_alex', name: 'Alex (Spanish)', lang: 'es' },
  { id: 'ff_siwis', name: 'Siwis (French)', lang: 'fr' },
  { id: 'if_sara', name: 'Sara (Italian)', lang: 'it' },
  { id: 'pf_dora', name: 'Dora (Portuguese)', lang: 'pt' },
  { id: 'hf_alpha', name: 'Alpha (Hindi)', lang: 'hi' },
]);

const KOKORO_LANG_DEFAULTS = Object.freeze({
  en: 'af_heart',
  es: 'ef_dora',
  fr: 'ff_siwis',
  it: 'if_sara',
  pt: 'pf_dora',
  hi: 'hf_alpha',
});

export const KOKORO_REMOTE_LANG_DEFAULTS = Object.freeze({
  en: 'af_heart',
  es: 'ef_dora',
  fr: 'ff_siwis',
  ja: 'jf_alpha',
  zh: 'zf_xiaobei',
  it: 'if_sara',
  pt: 'pf_dora',
  hi: 'hf_alpha',
});

const KOKORO_BROWSER_VOICE_PREFIXES = new Set([
  'af', 'am', 'bf', 'bm',
  'ef', 'em', 'ff', 'fm', 'hf', 'hm', 'if', 'im', 'pf', 'pm',
]);

const KOKORO_LANG_BY_PREFIX_CHAR = Object.freeze({
  a: 'en',
  b: 'en',
  e: 'es',
  f: 'fr',
  h: 'hi',
  i: 'it',
  p: 'pt',
});

export function normalizeKokoroLangCode(lang) {
  return String(lang || '').trim().toLowerCase().replace('_', '-').split('-')[0];
}

export function isKokoroBrowserVoiceSupported(voice) {
  const prefix = String(voice || '').trim().slice(0, 2).toLowerCase();
  return KOKORO_BROWSER_VOICE_PREFIXES.has(prefix);
}

export function kokoroVoiceLang(voice) {
  if (!isKokoroBrowserVoiceSupported(voice)) return '';
  const first = String(voice || '').trim().charAt(0).toLowerCase();
  return KOKORO_LANG_BY_PREFIX_CHAR[first] || '';
}

export function defaultKokoroVoiceForLang(lang) {
  const code = normalizeKokoroLangCode(lang);
  return (code && KOKORO_LANG_DEFAULTS[code]) || '';
}

export function isKokoroLangSupported(lang) {
  return Boolean(defaultKokoroVoiceForLang(lang));
}

export function isRemoteKokoroLangSupported(lang, remoteVoices = []) {
  const code = normalizeKokoroLangCode(lang);
  if (!code) return false;
  if (KOKORO_REMOTE_LANG_DEFAULTS[code]) return true;
  if (Array.isArray(remoteVoices) && remoteVoices.length) {
    for (const voice of remoteVoices) {
      if (!voice || typeof voice !== 'object') continue;
      const vid = String(voice.id || voice.name || '').trim();
      if (!vid) continue;
      const vLang = normalizeKokoroLangCode(voice.lang || voice.language || voice.locale);
      if (vLang && vLang === code) return true;
    }
  }
  return false;
}

export const ESPEAK_VOICE_BY_LANG_PREFIX = Object.freeze({
  es: 'es',
  fr: 'fr',
  hi: 'hi',
  it: 'it',
  pt: 'pt-br',
});

export function isKokoroVoiceCompatibleWithLang(voice, lang) {
  if (!isKokoroBrowserVoiceSupported(voice)) return false;
  const code = normalizeKokoroLangCode(lang);
  if (!code) return true;
  return kokoroVoiceLang(voice) === code;
}

export function espeakVoiceForLang(langCode) {
  const code = normalizeKokoroLangCode(langCode);
  return (code && ESPEAK_VOICE_BY_LANG_PREFIX[code]) || '';
}

export function resolveKokoroVoiceAndLang(rawVoice, rawLang) {
  const requestedVoice = String(rawVoice || '').trim();
  const requestedLang = normalizeKokoroLangCode(rawLang);
  if (requestedLang && !defaultKokoroVoiceForLang(requestedLang)) {
    throw new Error(
      `Browser Neural (Kokoro) does not support "${requestedLang}" offline. `
      + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
      + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
    );
  }
  if (!requestedVoice) {
    const voice = defaultKokoroVoiceForLang(requestedLang) || 'af_heart';
    return { voice, lang: requestedLang || kokoroVoiceLang(voice) };
  }
  if (!isKokoroBrowserVoiceSupported(requestedVoice)) {
    throw new Error(
      `Browser Neural (Kokoro) does not support voice "${requestedVoice}" offline. `
      + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
      + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
    );
  }
  const voiceLang = kokoroVoiceLang(requestedVoice);
  if (requestedLang && voiceLang !== requestedLang) {
    return { voice: defaultKokoroVoiceForLang(requestedLang), lang: requestedLang };
  }
  return { voice: requestedVoice, lang: requestedLang || voiceLang };
}
