import { fold } from '../lib/dom.js';

export const CATEGORY_ORDER = [
  ['actions', 'Actions'],
  ['lessons', 'Lessons'],
  ['words', 'Saved words'],
];

export const EMPTY_LIMITS = { actions: 10, lessons: 6, words: 6 };
export const QUERY_LIMITS = { actions: 8, lessons: 8, words: 10 };

export function scoreMatch(queryFolded, titleFolded, haystackFolded) {
  if (!queryFolded) return 1;
  const tokens = queryFolded.split(/\s+/).filter(Boolean);
  if (!tokens.length) return 1;

  let score = 0;
  let allSubstring = true;
  for (const token of tokens) {
    const inTitle = titleFolded.indexOf(token);
    if (inTitle === 0) {
      score += 120;
    } else if (inTitle > 0) {
      const boundary = /[\s\-_/–—]/.test(titleFolded[inTitle - 1]);
      score += boundary ? 95 : 70;
    } else {
      const inHay = haystackFolded.indexOf(token);
      if (inHay >= 0) {
        score += 45;
      } else {
        allSubstring = false;
        break;
      }
    }
  }
  if (allSubstring) return score;

  const compact = queryFolded.replace(/\s+/g, '');
  let pos = 0;
  let consecutive = 0;
  let bestRun = 0;
  for (let i = 0; i < titleFolded.length && pos < compact.length; i += 1) {
    if (titleFolded[i] === compact[pos]) {
      pos += 1;
      consecutive += 1;
      if (consecutive > bestRun) bestRun = consecutive;
    } else {
      consecutive = 0;
    }
  }
  if (pos === compact.length) {
    return 15 + bestRun * 4 - Math.min(10, Math.floor((titleFolded.length - compact.length) / 6));
  }
  return 0;
}

export function prepareSearchItem(item) {
  const title = item.title || '';
  const sub = item.sub || '';
  const meta = item.meta || '';
  const keywords = item.keywords || '';
  return {
    ...item,
    title,
    sub,
    meta,
    keywords,
    titleFolded: fold(title),
    haystackFolded: fold(`${title} ${sub} ${meta} ${keywords}`),
  };
}

function readAloudTitle(readerState) {
  if (readerState.loading) return 'Cancel loading read aloud';
  if (readerState.active) return 'Pause read aloud';
  if (readerState.paused) return 'Resume read aloud';
  return 'Read article aloud';
}

export function buildActionItems({
  routeHash = '',
  readerState = {},
  pairs = [],
  currentPair = null,
  formatPairLabel = (pair) => pair?.id || '',
  targetLangName = '',
  callbacks = {},
} = {}) {
  const pairList = Array.isArray(pairs) ? pairs : [];
  const currentIdx = currentPair ? pairList.findIndex((p) => p.id === currentPair.id) : -1;
  const nextPair = pairList.length > 1 ? pairList[(currentIdx + 1) % pairList.length] : null;
  const pairMeta = nextPair
    ? formatPairLabel(nextPair)
    : (currentPair ? formatPairLabel(currentPair) : '');
  const isReading = String(routeHash || '').startsWith('#/read/');
  const navigate = callbacks.navigate || (() => {});

  const items = [
    {
      id: 'act-library',
      category: 'actions',
      title: 'Go to Library',
      sub: 'Browse all shelves and lessons',
      meta: '',
      keywords: 'home articles reading shelves',
      run: () => navigate('#/library'),
    },
    {
      id: 'act-import',
      category: 'actions',
      title: '+ Weave a lesson',
      sub: 'Turn a link, EPUB, or pasted text into a bilingual lesson',
      meta: '',
      keywords: 'weave import add upload epub url link paste',
      run: () => callbacks.openImport?.(),
    },
    {
      id: 'act-review',
      category: 'actions',
      title: 'Start Review',
      sub: 'Review due spaced-repetition cards',
      meta: '',
      keywords: 'flashcards spaced repetition study due',
      run: () => navigate('#/review'),
    },
    {
      id: 'act-words',
      category: 'actions',
      title: 'Open Saved Words',
      sub: 'Search and manage your saved vocabulary',
      meta: '',
      keywords: 'cards deck vocabulary dictionary',
      run: () => navigate('#/cards'),
    },
    {
      id: 'act-progress',
      category: 'actions',
      title: 'Open Progress',
      sub: 'Milestones, 30-day activity, and frequent lookups',
      meta: '',
      keywords: 'stats analytics chart streak history',
      run: () => navigate('#/stats'),
    },
    {
      id: 'act-settings',
      category: 'actions',
      title: 'Open Settings',
      sub: 'AI models, Voice & Audio (TTS), and shortcuts',
      meta: '',
      keywords: 'preferences config llm provider ollama lmstudio tts voice audio speech kokoro',
      run: () => callbacks.openSettings?.(),
    },
    ...(isReading ? [
      {
        id: 'act-read-aloud',
        category: 'actions',
        title: readAloudTitle(readerState),
        sub: 'Toggle sentence-by-sentence audio playback',
        meta: 'R',
        keywords: 'audio speech listen tts play pause cancel stop resume read aloud',
        run: () => callbacks.toggleReading?.(),
      },
      {
        id: 'act-read-rate',
        category: 'actions',
        title: 'Cycle read-aloud speed',
        sub: `Current speed: ${readerState.rate ?? 1}×`,
        meta: '- / +',
        keywords: 'audio speech speed rate tempo slower faster',
        run: () => callbacks.cycleReadRate?.(),
      },
      {
        id: 'act-read-target-only',
        category: 'actions',
        title: `Read aloud: ${readerState.targetOnly ? 'include both languages' : `${targetLangName} only`}`,
        sub: 'Switch between bilingual and target-only audio',
        meta: '',
        keywords: 'audio speech target only bilingual',
        run: () => callbacks.toggleReadTargetOnly?.(),
      },
    ] : []),
    {
      id: 'act-pair',
      category: 'actions',
      title: 'Switch language pair',
      sub: nextPair ? `Switch to ${formatPairLabel(nextPair)}` : 'Switch active language pair',
      meta: pairMeta,
      keywords: `language switch pair ${pairList.map((p) => `${p.id} ${formatPairLabel(p)}`).join(' ')}`,
      run: () => callbacks.cycleLanguagePair?.(),
    },
    {
      id: 'act-shortcuts',
      category: 'actions',
      title: 'Keyboard shortcuts',
      sub: 'Global, reader, and review keys',
      meta: '?',
      keywords: 'help keys hotkeys cheatsheet',
      run: () => callbacks.openShortcuts?.(),
    },
  ];

  return items.map(prepareSearchItem);
}

export function mapLessons(articles, { targetLangName = '', onOpenLesson = () => {} } = {}) {
  return (articles || []).map((article) => {
    const coverage = article.coverage || {};
    const text = coverage.text || {};
    const known = Math.round((text.token_ratio || 0) * 100);
    const hasKnown = (text.types || 0) > 0 && known > 0;
    const ratio = Math.round(((article.stats?.target_ratio ?? article.stats?.spanish_ratio) || 0) * 100);
    const metaParts = [
      article.level || '',
      hasKnown ? `${known}% known` : `${ratio}% ${targetLangName}`,
    ].filter(Boolean);
    return prepareSearchItem({
      id: `lesson:${article.slug}`,
      category: 'lessons',
      title: article.title || article.slug,
      sub: article.author || '',
      meta: metaParts.join(' · '),
      keywords: [article.slug, article.author, article.level, article.shelf].filter(Boolean).join(' '),
      run: () => onOpenLesson(article.slug),
    });
  });
}

export function mapWords(words, { onOpenWord = () => {} } = {}) {
  return (words || []).map((word) => prepareSearchItem({
    id: `word:${word.id ?? word.term}`,
    category: 'words',
    title: word.term || '',
    sub: word.gloss || '',
    meta: word.stage || 'new',
    keywords: [word.lemma, word.gloss, word.pos, word.stage, word.article_title].filter(Boolean).join(' '),
    run: () => onOpenWord(word.term),
  }));
}

export function rankPaletteSections(pools, query = '', { limits, categories = CATEGORY_ORDER } = {}) {
  const trimmed = String(query || '').trim();
  const queryFolded = fold(trimmed);
  const activeLimits = limits || (queryFolded ? QUERY_LIMITS : EMPTY_LIMITS);
  const sections = [];
  const flat = [];

  for (const [key, label] of categories) {
    const items = pools?.[key] || [];
    if (!items.length) continue;
    const scored = [];
    for (const item of items) {
      const titleFolded = item.titleFolded ?? fold(item.title);
      const haystackFolded = item.haystackFolded
        ?? fold(`${item.title} ${item.sub || ''} ${item.meta || ''} ${item.keywords || ''}`);
      const score = scoreMatch(queryFolded, titleFolded, haystackFolded);
      if (score > 0) scored.push({ item, score });
    }
    if (!scored.length) continue;
    if (queryFolded) {
      scored.sort((a, b) => b.score - a.score || a.item.title.localeCompare(b.item.title));
    }
    const limit = activeLimits[key];
    const chosen = (typeof limit === 'number' ? scored.slice(0, limit) : scored).map((entry) => entry.item);
    const startIdx = flat.length;
    flat.push(...chosen);
    sections.push({ key, label, items: chosen, startIdx });
  }

  return { query: trimmed, queryFolded, sections, flat };
}
