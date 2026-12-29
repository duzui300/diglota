/**
 * Shared client-side orthography normalization helpers.
 *
 * Canonicalizes apostrophe variants, folds combining marks, and applies target
 * `stem_rules.pre_replacements` consistently across cloze blanking, context
 * highlighting, stemming, and Produce grading.
 */

export const APOSTROPHE_VARIANTS_RE = /[\u2018\u2019\u02BC]/g;
const COMBINING_MARK_RE = /^\p{M}$/u;
const STRIP_COMBINING_RE = /\p{M}/gu;

export function normalizeApostrophes(text) {
  return String(text ?? '').replace(APOSTROPHE_VARIANTS_RE, "'");
}

export function foldOrthographyUnit(text) {
  return normalizeApostrophes(text)
    .toLowerCase()
    .normalize('NFD')
    .replace(STRIP_COMBINING_RE, '');
}

export function applyReplacements(text, pairs) {
  let out = String(text ?? '');
  if (!Array.isArray(pairs) || !pairs.length) return out;
  for (const pair of pairs) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0]) {
      out = out.split(String(pair[0])).join(String(pair[1]));
    }
  }
  return out;
}

export function getPreReplacements(pairOrRules) {
  const raw = pairOrRules?.target?.stem_rules?.pre_replacements
    ?? pairOrRules?.stem_rules?.pre_replacements
    ?? pairOrRules?.pre_replacements
    ?? (Array.isArray(pairOrRules) ? pairOrRules : null);
  if (!Array.isArray(raw) || !raw.length) return [];
  const out = [];
  for (const pair of raw) {
    if (!Array.isArray(pair) || pair.length !== 2) continue;
    const from = foldOrthographyUnit(pair[0]);
    const to = foldOrthographyUnit(pair[1]);
    if (from && from !== to) out.push([from, to]);
  }
  return out;
}

export function foldOrthography(text, pairOrRules = null) {
  const folded = foldOrthographyUnit(text);
  const replacements = getPreReplacements(pairOrRules);
  if (!replacements.length) return folded;
  return applyReplacements(folded, replacements);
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

export function foldOrthographyWithMap(raw, pairOrRules = null) {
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
    const foldedCh = foldOrthographyUnit(ch);
    for (let k = 0; k < foldedCh.length; k += 1) {
      folded += foldedCh[k];
      starts.push(i);
      ends.push(end);
    }
    i = end;
  }

  const replacements = getPreReplacements(pairOrRules);
  if (!replacements.length) return { folded, starts, ends };
  return applyMappedReplacements(folded, starts, ends, replacements);
}
