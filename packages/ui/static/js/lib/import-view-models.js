import { escapeHtml } from './dom.js';
import {
  baseCode,
  baseName,
  findPairById as defaultFindPairById,
  getAllSupportedPairs,
  getLanguagePair,
  pairLabel,
  targetCode,
} from './language.js';
import { findMatchingLanguagePair, primaryLangSubtag } from './text-utils.js';
import { buildShareWarnings } from './share-warnings.js';

export const MIN_SOURCE_WORDS = 120;
export const MAX_TEXT_CHARS = 500_000;
export const MAX_TITLE_CHARS = 400;
export const MAX_BYLINE_CHARS = 200;
export const MAX_URL_CHARS = 2048;

export function buildDiglotCalloutModel(
  inspectedShare,
  {
    activePair = getLanguagePair(),
    findPairById = defaultFindPairById,
    renderWarnings = buildShareWarnings,
  } = {},
) {
  if (!inspectedShare?.ok) return null;
  const lessonPairId = inspectedShare.language_pair || null;
  const lookupPair = typeof findPairById === 'function' ? findPairById : defaultFindPairById;
  const lessonPair = lessonPairId ? lookupPair(lessonPairId) : null;
  const isCrossPair = Boolean(lessonPairId && lessonPairId !== activePair?.id);
  const lessonPairName = lessonPair ? pairLabel(lessonPair) : (lessonPairId || '');
  const warningsHtml = renderWarnings(inspectedShare, {
    isCrossPair,
    lessonPairName,
    activePair,
  });

  const headline = `Ready-made lesson detected${lessonPairName ? ` (${lessonPairName})` : ''}.`;
  const subtext = isCrossPair
    ? `This lesson uses ${lessonPairName}. Import and switch pairs so it appears in your library right away.`
    : 'Import directly into your library with no AI model needed.';
  const actionsHtml = isCrossPair
    ? `<button type="button" class="btn primary sm" id="import-diglot-switch">Import &amp; switch to ${escapeHtml(lessonPairName)}</button>
             <button type="button" class="btn sm" id="import-diglot-direct">Import only</button>`
    : '<button type="button" class="btn primary sm" id="import-diglot-direct">Import offline</button>';

  const html = `
    <div class="diglot-offline-banner">
      <div>
        <strong>${escapeHtml(headline)}</strong>
        <span class="small muted">${escapeHtml(subtext)}</span>
      </div>
      <div class="row" style="gap:6px">
        ${actionsHtml}
      </div>
    </div>
    ${warningsHtml}`;

  const summaryParts = [`${headline} ${subtext}`];
  if (inspectedShare.intact === false) {
    summaryParts.push('This lesson was edited after export.');
  }
  if (inspectedShare.duplicate?.title) {
    summaryParts.push(`Already in your library: matches ${inspectedShare.duplicate.title}.`);
  }

  return {
    lessonPairId,
    lessonPairName,
    isCrossPair,
    headline,
    subtext,
    html,
    announcement: summaryParts.join(' '),
  };
}

export function buildChapterOptionsHtml(chapters) {
  return (chapters || []).map((ch, i) => {
    const words = Number(ch.words || 0);
    const charCount = String(ch.text || '').length;
    const statusTag = charCount > MAX_TEXT_CHARS
      ? ' — too long'
      : (words < MIN_SOURCE_WORDS ? ' — too short' : '');
    return `<option value="${i}">Chapter ${i + 1}: ${escapeHtml(ch.title)} (${words.toLocaleString()} words${statusTag})</option>`;
  }).join('');
}

export function buildFileStatusText(filename, chapters) {
  const list = chapters || [];
  const totalWords = list.reduce((sum, ch) => sum + Number(ch.words || 0), 0);
  return list.length > 1
    ? `${filename} (${list.length} chapters, ${totalWords.toLocaleString()} words)`
    : `${filename} (${totalWords.toLocaleString()} words)`;
}

export function buildChapterSelectionModel(extractedDoc, idx) {
  const chapters = extractedDoc?.chapters;
  if (!chapters || !chapters.length) return null;
  const chapter = chapters[idx] || chapters[0];
  const isMultiChapter = chapters.length > 1;
  const selectedText = chapter.text || '';
  const words = Number(chapter.words || 0);
  const charCount = selectedText.length;
  const tooLong = charCount > MAX_TEXT_CHARS;
  const tooShort = !tooLong && words < MIN_SOURCE_WORDS;
  const isBlocked = tooLong || tooShort;

  const rawTitle = isMultiChapter
    ? `${extractedDoc.title}: ${chapter.title}`
    : (chapter.title || extractedDoc.title || '');
  const title = rawTitle.slice(0, MAX_TITLE_CHARS);

  if (isBlocked) {
    const actionHint = tooLong
      ? (isMultiChapter ? 'Pick another chapter.' : 'Split the file into smaller parts.')
      : (isMultiChapter ? 'Pick another chapter.' : 'Choose a longer file.');
    const warningText = tooLong
      ? `Too long to weave (${charCount.toLocaleString()} characters — maximum ${MAX_TEXT_CHARS.toLocaleString()} characters allowed). ${actionHint}`
      : `Too short to weave (${words.toLocaleString()} words — minimum ${MIN_SOURCE_WORDS} words required). ${actionHint}`;
    return {
      isMultiChapter,
      selectedText,
      tooLong,
      tooShort,
      isBlocked: true,
      title,
      warningText,
      previewHtml: `<span class="import-chapter-warn">${escapeHtml(warningText)}</span>`,
      previewText: '',
      announcement: warningText,
    };
  }

  const previewText = chapter.preview
    ? `${words.toLocaleString()} words — ${chapter.preview}`
    : `${words.toLocaleString()} words`;
  return {
    isMultiChapter,
    selectedText,
    tooLong: false,
    tooShort: false,
    isBlocked: false,
    title,
    warningText: '',
    previewHtml: '',
    previewText,
    announcement: '',
  };
}

function buildLangMismatchModel(detectedLang, activePair, supportedPairs) {
  const detectedSubtag = primaryLangSubtag(detectedLang);
  const activeBase = baseCode(activePair);
  const activeBaseSubtag = primaryLangSubtag(activeBase);
  if (!detectedSubtag || !activeBaseSubtag || detectedSubtag === activeBaseSubtag) {
    return { hasMismatch: false, html: '', note: '' };
  }
  const matchingPair = findMatchingLanguagePair(detectedLang, activeBase, targetCode(activePair), supportedPairs);
  const switchBtn = matchingPair
    ? `<button type="button" class="btn sm" data-preflight-switch-pair="${escapeHtml(matchingPair.id)}">Switch to ${escapeHtml(pairLabel(matchingPair))}</button>`
    : '';
  const activeBaseLabel = baseName(activePair);
  const html = `
    <div class="import-lang-mismatch">
      <span>This article looks like <strong>${escapeHtml(detectedLang)}</strong>, but your active pair starts from <strong>${escapeHtml(activeBaseLabel)}</strong> (${escapeHtml(pairLabel(activePair))}).</span>
      ${switchBtn}
    </div>`;
  const note = ` Detected ${detectedLang}, which differs from your active base language ${activeBaseLabel}.`;
  return { hasMismatch: true, html, note };
}

function buildDuplicateNoticeModel(duplicate) {
  if (!duplicate || !duplicate.slug) return { hasDuplicate: false, html: '', note: '' };
  const title = duplicate.title || duplicate.slug;
  const html = `
    <div class="panel duplicate import-duplicate-notice">
      <h3>Already in your library</h3>
      <p class="panel-sub">Matches <a href="#/read/${encodeURIComponent(duplicate.slug)}" data-import-open-duplicate>${escapeHtml(title)}</a>. You can still weave a new copy.</p>
    </div>`;
  const note = ` Already in your library: matches ${title}.`;
  return { hasDuplicate: true, html, note };
}

export function buildPreflightResultModel(
  inspected,
  { activePair = getLanguagePair(), supportedPairs = getAllSupportedPairs() } = {},
) {
  if (!inspected) return null;
  const title = inspected.title || 'Untitled';
  const words = Number(inspected.words || 0);
  const paragraphs = Number(inspected.paragraphs || 0);
  const warnings = Array.isArray(inspected.warnings) ? inspected.warnings.filter(Boolean) : [];
  const warningsHtml = warnings.length
    ? `<div class="import-preflight-warnings">${warnings.map((w) => `<div>${escapeHtml(w)}</div>`).join('')}</div>`
    : '';
  const mismatch = buildLangMismatchModel(inspected.lang, activePair, supportedPairs);
  const duplicate = buildDuplicateNoticeModel(inspected.duplicate);
  const hasLangMismatch = Boolean(mismatch.hasMismatch);
  const hasDuplicate = Boolean(duplicate.hasDuplicate);
  const requiresConfirmation = hasLangMismatch || hasDuplicate;
  const excerptHtml = inspected.excerpt
    ? `<p class="import-preflight-excerpt">${escapeHtml(inspected.excerpt)}</p>`
    : '';
  const html = `
    <div class="import-preflight-card" data-preflight-ok="1">
      <h3 class="import-preflight-title">${escapeHtml(title)}</h3>
      <div class="import-preflight-meta">${words.toLocaleString()} words · ${paragraphs} paragraphs · Ready to weave</div>
      ${excerptHtml}
      ${warningsHtml}
    </div>
    ${mismatch.html}
    ${duplicate.html}`;

  const warningsNote = warnings.length ? ` ${warnings.join(' ')}` : '';
  const announcement = `${title}: ${words.toLocaleString()} words, ${paragraphs} paragraphs, ready to weave.${warningsNote}${mismatch.note}${duplicate.note}`;
  const warningSummary = [mismatch.note.trim(), duplicate.note.trim()].filter(Boolean).join(' ');
  const pauseAnnouncement = requiresConfirmation
    ? `Weave paused. ${warningSummary} Review the warning or select Weave anyway to continue.`
    : '';

  return {
    title,
    words,
    paragraphs,
    warnings,
    hasLangMismatch,
    hasDuplicate,
    requiresConfirmation,
    pauseAnnouncement,
    html,
    announcement,
  };
}

function normalizeHttpSourceUrl(candidate) {
  const cleaned = String(candidate || '').trim();
  if (!cleaned) return null;
  if (/^https?:\/\//i.test(cleaned)) {
    return cleaned.length <= MAX_URL_CHARS ? cleaned : null;
  }
  const withScheme = `https://${cleaned}`;
  return withScheme.length <= MAX_URL_CHARS ? withScheme : null;
}

export function buildLinkImportBody(
  validatedUrl,
  inspected,
  { titleHint = '', level, ratio, weave } = {},
) {
  const cleanUserTitle = String(titleHint || '').trim();
  const cleanInspectedTitle = String(inspected?.title || '').trim();
  const cleanInspectedByline = typeof inspected?.byline === 'string'
    ? inspected.byline.trim().slice(0, MAX_BYLINE_CHARS).trim()
    : '';
  const extractedText = typeof inspected?.plain_text === 'string' ? inspected.plain_text.trim() : '';
  const canReuseText = Boolean(extractedText) && extractedText.length <= MAX_TEXT_CHARS;

  if (canReuseText) {
    const resolvedSourceUrl = normalizeHttpSourceUrl(inspected?.source_url)
      || normalizeHttpSourceUrl(validatedUrl);
    const resolvedTitleHint = (cleanUserTitle || cleanInspectedTitle).slice(0, MAX_TITLE_CHARS) || null;
    return {
      url: null,
      text: extractedText,
      source_url: resolvedSourceUrl,
      title_hint: resolvedTitleHint,
      ...(cleanInspectedByline ? { byline_hint: cleanInspectedByline } : {}),
      level,
      ratio,
      weave,
    };
  }

  return {
    url: validatedUrl || null,
    text: null,
    source_url: null,
    title_hint: cleanUserTitle || null,
    level,
    ratio,
    weave,
  };
}

export function buildPreflightErrorModel(mode, err) {
  const message = err?.message || 'Could not inspect this article.';
  const canSwitchToPaste = mode === 'link';
  const actionHtml = canSwitchToPaste
    ? '<div class="row" style="margin-top:8px"><button type="button" class="btn sm" id="import-preflight-paste">Switch to Paste</button></div>'
    : '';
  const html = `
    <div class="import-preflight-card is-error">
      <p class="small" style="margin:0;color:var(--bad)">${escapeHtml(message)}</p>
      ${actionHtml}
    </div>`;
  return {
    message,
    canSwitchToPaste,
    html,
    announcement: message,
  };
}

function validateLinkInput(cleanUrl) {
  if (!cleanUrl) {
    return { ok: false, field: 'url', message: 'Paste a URL first, or switch to a file or pasted text.' };
  }
  if (cleanUrl.length > MAX_URL_CHARS) {
    return {
      ok: false,
      field: 'url',
      message: `URL is too long (${cleanUrl.length.toLocaleString()} characters — maximum is ${MAX_URL_CHARS.toLocaleString()}).`,
    };
  }
  return null;
}

function validateFileInput(cleanText, { hasChapterPicker = false, isChapterTooLong = false, isChapterTooShort, words } = {}) {
  if (!cleanText) {
    return { ok: false, field: 'file', message: 'Drop or choose an .epub, .txt, or .md file first.' };
  }
  if (Boolean(isChapterTooLong) || cleanText.length > MAX_TEXT_CHARS) {
    return {
      ok: false,
      field: 'file',
      message: `Selected text is too long (${cleanText.length.toLocaleString()} characters — maximum is ${MAX_TEXT_CHARS.toLocaleString()}). Split the file into smaller parts or pick another chapter.`,
    };
  }
  const tooShort = isChapterTooShort !== undefined
    ? Boolean(isChapterTooShort)
    : (words != null
      ? Number(words) < MIN_SOURCE_WORDS
      : cleanText.split(/\s+/).filter(Boolean).length < MIN_SOURCE_WORDS);
  if (tooShort) {
    return {
      ok: false,
      field: 'file',
      message: hasChapterPicker
        ? `Selected chapter has fewer than ${MIN_SOURCE_WORDS} words. Pick another chapter.`
        : `Selected file has fewer than ${MIN_SOURCE_WORDS} words. Choose a longer file.`,
    };
  }
  return null;
}

function validatePasteInput(cleanText) {
  if (!cleanText) {
    return { ok: false, field: 'text', message: 'Paste the article text first.' };
  }
  if (cleanText.length > MAX_TEXT_CHARS) {
    return {
      ok: false,
      field: 'text',
      message: `Pasted text is too long (${cleanText.length.toLocaleString()} characters — maximum is ${MAX_TEXT_CHARS.toLocaleString()}). Paste a shorter excerpt or split it into parts.`,
    };
  }
  return null;
}

export function validateImportInputValues(
  mode,
  {
    url = '',
    text = '',
    title = '',
    sourceUrl = '',
    hasChapterPicker = false,
    isChapterTooLong = false,
    isChapterTooShort,
    words,
  } = {},
) {
  const isLink = mode === 'link';
  const isFile = mode === 'file';
  const cleanUrl = isLink ? String(url || '').trim() : '';
  const cleanText = isLink ? '' : String(text || '').trim();
  const cleanTitle = String(title || '').trim();
  const cleanSourceUrl = (!isLink && !isFile) ? String(sourceUrl || '').trim() : '';

  const modeError = isLink
    ? validateLinkInput(cleanUrl)
    : (isFile
      ? validateFileInput(cleanText, { hasChapterPicker, isChapterTooLong, isChapterTooShort, words })
      : validatePasteInput(cleanText));
  if (modeError) return modeError;

  if (cleanTitle.length > MAX_TITLE_CHARS) {
    return {
      ok: false,
      field: 'title',
      message: `Title is too long (${cleanTitle.length.toLocaleString()} characters — maximum is ${MAX_TITLE_CHARS.toLocaleString()}).`,
    };
  }
  if (cleanSourceUrl.length > MAX_URL_CHARS) {
    return {
      ok: false,
      field: 'sourceUrl',
      message: `Original URL is too long (${cleanSourceUrl.length.toLocaleString()} characters — maximum is ${MAX_URL_CHARS.toLocaleString()}).`,
    };
  }
  return {
    ok: true,
    isLink,
    url: cleanUrl,
    text: cleanText,
    title: cleanTitle,
    sourceUrl: cleanSourceUrl,
  };
}

export function validatePreflightInputValues(mode, values = {}) {
  return validateImportInputValues(mode === 'link' ? 'link' : 'paste', values);
}
