/**
 * Pure phoneme sanitization and token-safe text/phoneme chunking helpers for
 * in-browser Kokoro ONNX neural TTS.
 */

const KOKORO_PHONEME_DISALLOWED = /[^AIOQSTWYabcdefghijklmnopqrstuvwxyzæçðøŋœɐɑɒɔɕɖəɚɛɜɟɡɣɤɥɨɪɯɰɲɳɴɸɹɾɻʁɽʂʃʈʊʋʌʎʒʔʝʣʤʥʦʧʨʰʲˈˌː̃βθχᵊᵝᵻꭧ;:,.!?—…"()“”\s]/gu;

export const MAX_KOKORO_TOKENS = 450;
export const MAX_ENGLISH_CHARS = 250;

export function sanitizeKokoroPhonemes(raw) {
  return String(raw || '')
    .replace(/-/g, ' ')
    .replace(/।/g, '.')
    .replace(KOKORO_PHONEME_DISALLOWED, '')
    .replace(/\s+/gu, ' ')
    .trim();
}

export function tokenLengthOf(inputIds) {
  if (!inputIds) return 0;
  if (Array.isArray(inputIds.dims) && inputIds.dims.length) {
    return Number(inputIds.dims[inputIds.dims.length - 1]) || 0;
  }
  if (typeof inputIds.size === 'number') return inputIds.size;
  if (typeof inputIds.length === 'number') return inputIds.length;
  if (inputIds.data && typeof inputIds.data.length === 'number') return inputIds.data.length;
  return 0;
}

export function splitLongStringByWords(text, maxChars = MAX_ENGLISH_CHARS) {
  const cleaned = String(text || '').trim();
  if (!cleaned) return [];
  if (cleaned.length <= maxChars) return [cleaned];

  const segments = [];
  const clauses = cleaned.match(/[^.!?;:,\n]+[.!?;:,\n]*\s*/g) || [cleaned];
  let current = '';

  const flushCurrent = () => {
    const trimmed = current.trim();
    if (trimmed) segments.push(trimmed);
    current = '';
  };

  for (const rawClause of clauses) {
    const clause = rawClause.trim();
    if (!clause) continue;
    if (current && current.length + 1 + clause.length <= maxChars) {
      current = `${current} ${clause}`;
      continue;
    }
    if (current) flushCurrent();
    if (clause.length <= maxChars) {
      current = clause;
      continue;
    }
    const words = clause.split(/\s+/);
    for (const word of words) {
      if (!word) continue;
      if (current && current.length + 1 + word.length <= maxChars) {
        current = `${current} ${word}`;
      } else if (word.length <= maxChars) {
        if (current) flushCurrent();
        current = word;
      } else {
        if (current) flushCurrent();
        for (let i = 0; i < word.length; i += maxChars) {
          segments.push(word.slice(i, i + maxChars));
        }
      }
    }
  }
  flushCurrent();
  return segments;
}

export function splitPhonemeSegmentForTokenizer(segment, tokenizer, maxTokens = MAX_KOKORO_TOKENS) {
  const tokenized = tokenizer(segment, { truncation: true });
  const inputIds = tokenized?.input_ids;
  if (!inputIds) {
    throw new Error('Failed to tokenize Kokoro phonemes.');
  }
  const len = tokenLengthOf(inputIds);
  if (len <= maxTokens) {
    return [{ text: segment, inputIds }];
  }

  const words = segment.split(/\s+/).filter(Boolean);
  if (words.length <= 1) {
    if (segment.length <= 2) return [{ text: segment, inputIds }];
    const mid = Math.ceil(segment.length / 2);
    return [
      ...splitPhonemeSegmentForTokenizer(segment.slice(0, mid).trim(), tokenizer, maxTokens),
      ...splitPhonemeSegmentForTokenizer(segment.slice(mid).trim(), tokenizer, maxTokens),
    ];
  }
  const mid = Math.ceil(words.length / 2);
  const left = words.slice(0, mid).join(' ');
  const right = words.slice(mid).join(' ');
  return [
    ...splitPhonemeSegmentForTokenizer(left, tokenizer, maxTokens),
    ...splitPhonemeSegmentForTokenizer(right, tokenizer, maxTokens),
  ];
}

export function buildTokenSafePhonemeChunks(clauses, tokenizer, maxTokens = MAX_KOKORO_TOKENS) {
  const joined = clauses.join(' ').trim();
  const fullTokenized = tokenizer(joined, { truncation: true });
  const fullIds = fullTokenized?.input_ids;
  if (!fullIds) {
    throw new Error('Failed to tokenize Kokoro phonemes.');
  }
  if (tokenLengthOf(fullIds) <= maxTokens) {
    return [{ text: joined, inputIds: fullIds }];
  }

  const chunks = [];
  let current = '';
  let currentIds = null;

  for (const clause of clauses) {
    const candidate = current ? `${current} ${clause}` : clause;
    const candTokenized = tokenizer(candidate, { truncation: true });
    const candIds = candTokenized?.input_ids;
    if (!candIds) {
      throw new Error('Failed to tokenize Kokoro phonemes.');
    }
    if (tokenLengthOf(candIds) <= maxTokens) {
      current = candidate;
      currentIds = candIds;
      continue;
    }
    if (current && currentIds) {
      chunks.push({ text: current, inputIds: currentIds });
      current = '';
      currentIds = null;
    }
    const splitParts = splitPhonemeSegmentForTokenizer(clause, tokenizer, maxTokens);
    if (splitParts.length === 1) {
      current = splitParts[0].text;
      currentIds = splitParts[0].inputIds;
    } else {
      chunks.push(...splitParts);
    }
  }
  if (current && currentIds) {
    chunks.push({ text: current, inputIds: currentIds });
  }
  return chunks;
}
