import { $, $$, escapeHtml, isImeComposing } from './lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from './lib/busy-action.js';
import { toast } from './lib/toast.js';
import { api } from './lib/api.js';
import { invalidateGlossary } from './lib/glossary-cache.js';
import { installGlobalErrorHandlers, logWarn } from './lib/diag.js';
import { onLibraryChanged, onPairChanged, onReaderPairChanged, onVocabChanged } from './lib/events.js';
import { hasOpenOverlay } from './lib/focus.js';
import {
  activeReadingAids,
  baseCode,
  getLanguagePair,
  pairLabel,
  targetCode,
} from './lib/language.js';
import {
  applyPrefs,
  getEffectiveReadingAidPair,
  getReadingAidMode,
  prefs,
  refreshDuePill,
  runRouteCleanups,
  savePref,
  setReadingAidMode,
  statusInfo,
  switchLanguagePair,
} from './lib/state.js';
import { syncLanguageLabels } from './components/shell.js';
import { invalidateImportOptions } from './components/import-controls.js';
import { closeVoicesPopover, initSpeech } from './components/read-player.js';
import {
  reader,
  refreshVoices,
  stopReading,
  syncTtsConfig,
  toggleReading,
} from './lib/speech.js';
import {
  closeModal,
  closePopover,
  focusSelectionBar,
  hideSelectionBar,
  initOverlays,
} from './components/overlays.js';
import {
  closePalette,
  invalidatePaletteCache,
  isPaletteOpen,
  openPalette,
  registerPaletteActions,
} from './components/palette.js';
import { closeActivity, connectJobStream, initJobs, onJobUpdate } from './components/jobs.js';
import { invalidateLibraryCache, viewLibrary } from './views/library.js';
import { currentReaderProgress, hydrateInlineIpaCues, saveProgress, viewReader } from './views/reader.js';
import { resetCardsState } from './views/cards.js';
import { openCardsWithQuery, viewCards, viewReview } from './views/review.js';
import { viewStats } from './views/stats.js';
import { openImport, openSettings, openShortcutsModal } from './modals/modals.js';

function syncRouteTitleAndFocus(path, isReading) {
  const view = $('#view');
  const h1 = view ? $('h1', view) : null;
  const headingText = h1 ? h1.textContent.trim() : '';

  if (isReading) {
    document.title = headingText ? `${headingText} — Diglota` : 'Reader — Diglota';
  } else if (path === 'review') {
    document.title = 'Review — Diglota';
  } else if (path === 'cards') {
    document.title = 'Saved words — Diglota';
  } else if (path === 'stats') {
    document.title = 'Progress — Diglota';
  } else {
    document.title = 'Library — Diglota';
  }

  if (!view) return;
  const active = document.activeElement;
  if (active && active !== view && view.contains(active)) return;
  if (h1) {
    if (!h1.hasAttribute('tabindex')) h1.setAttribute('tabindex', '-1');
    try { h1.focus({ preventScroll: true }); } catch { h1.focus(); }
  } else if (active !== view) {
    try { view.focus({ preventScroll: true }); } catch { view.focus(); }
  }
}

let routeGen = 0;

async function route() {
  const gen = ++routeGen;
  runRouteCleanups();
  if (isPaletteOpen()) closePalette({ restore: false });
  closePopover({ restore: false });
  closeActivity({ restore: false });
  hideSelectionBar();
  const hash = location.hash || '#/library';
  const [, path, param] = hash.match(/^#\/([^/]*)\/?(.*)$/) || [, 'library', ''];
  const isReading = path === 'read' && Boolean(param);
  document.body.classList.toggle('is-reading', isReading);
  if (!isReading) stopReading();
  window.scrollTo({ top: 0 });
  try {
    if (isReading) {
      await viewReader(decodeURIComponent(param));
    } else if (path === 'review') {
      await viewReview();
    } else if (path === 'cards') {
      await viewCards();
    } else if (path === 'stats') {
      await viewStats();
    } else {
      await viewLibrary();
    }
    if (gen !== routeGen) return;
    syncRouteTitleAndFocus(path, isReading);
    syncBarHeights();
  } catch (err) {
    if (gen !== routeGen || err?.name === 'AbortError') return;
    $('#view').innerHTML = `<div class="empty"><h3>Something went wrong</h3><p>${escapeHtml(err.message)}</p></div>`;
    document.title = 'Error — Diglota';
    const view = $('#view');
    if (view) {
      try { view.focus({ preventScroll: true }); } catch { view.focus(); }
    }
  }
}

window.addEventListener('hashchange', () => {
  if (location.hash === '#view') return;
  route();
});

const skipLink = $('a.skip');
if (skipLink) {
  skipLink.addEventListener('click', (event) => {
    event.preventDefault();
    const view = $('#view');
    if (view) {
      try { view.focus({ preventScroll: false }); } catch { view.focus(); }
    }
  });
}

onJobUpdate((job, { justSettled }) => {
  if (justSettled && job.status === 'done' && job.kind === 'import') {
    invalidateLibraryCache();
    invalidatePaletteCache();
    if (location.hash === '' || location.hash === '#/library') {
      viewLibrary({ backgroundRefresh: true });
    }
  }
});

document.addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    if (isPaletteOpen()) closePalette(); else openPalette();
    return;
  }

  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)
    || Boolean(event.target && event.target.isContentEditable);

  if (event.key === 'Escape') {
    if (isImeComposing(event)) return;
    if (isPaletteOpen()) { closePalette(); return; }
    if (!$('#modal').hidden) { closeModal(); return; }
    if (!$('#popover').hidden) { closePopover(); return; }
    if (!$('#selection-bar').hidden) { hideSelectionBar({ restoreFocus: true }); return; }
    if (!$('#activity').hidden) { closeActivity(); return; }
    const voicesPopover = $('#player-voices-popover');
    if (voicesPopover && !voicesPopover.hidden) {
      event.preventDefault();
      closeVoicesPopover({ restoreFocus: true });
      return;
    }
    if (reader.open) { stopReading(); return; }
  }

  if ((event.shiftKey && event.key === 'F10')
    || (event.altKey && !event.ctrlKey && !event.metaKey && event.key.toLowerCase() === 'a')) {
    if (focusSelectionBar()) {
      event.preventDefault();
      return;
    }
  }

  if (typing || hasOpenOverlay()) return;
  if (!prefs.shortcutsEnabled || event.ctrlKey || event.metaKey || event.altKey) return;

  if (event.key === '?') {
    event.preventDefault();
    openShortcutsModal();
  }
});

$$('#seg-reading-mode [data-reading-mode]').forEach((button) => {
  button.addEventListener('click', () => savePref('readingMode', button.dataset.readingMode));
});
$$('#seg-gloss-mode [data-gloss-mode]').forEach((button) => {
  button.addEventListener('click', () => {
    if (prefs.readingMode === 'target') return;
    savePref('glossMode', button.dataset.glossMode);
  });
});

const AID_MODE_LABELS = {
  adaptive: 'Auto',
  all: 'All',
  off: 'Off',
  on: 'On',
};

function renderReaderAids() {
  const host = $('#reader-aids');
  if (!host) return;
  const aids = activeReadingAids(getEffectiveReadingAidPair());
  if (!aids.length) {
    host.hidden = true;
    host.innerHTML = '';
    return;
  }
  host.hidden = false;
  host.innerHTML = aids.map((aid) => {
    const label = escapeHtml(aid.label);
    const aidId = escapeHtml(aid.id);
    const aidLang = escapeHtml(aid.lang || '');
    if (aid.kind === 'phonetic') {
      return `<button type="button" class="btn ghost sm reader-aid-toggle" data-aid-toggle="${aidId}" data-aid-lang="${aidLang}" aria-pressed="false" title="Toggle inline ${label} pronunciation cues">${label}</button>`;
    }
    const buttons = aid.modes.map((mode) => {
      const m = escapeHtml(mode);
      const text = escapeHtml(AID_MODE_LABELS[mode] || mode);
      return `<button type="button" data-aid-id="${aidId}" data-aid-lang="${aidLang}" data-aid-mode="${m}">${text}</button>`;
    }).join('');
    return `<div class="reader-aid-group" data-aid-group="${aidId}">
      <span class="reader-aid-label">${label}</span>
      <div class="reader-seg" role="group" aria-label="${label} reading aid">${buttons}</div>
    </div>`;
  }).join('');
}

const readerAidsHost = $('#reader-aids');
if (readerAidsHost) {
  readerAidsHost.addEventListener('click', (event) => {
    const currentAids = activeReadingAids(getEffectiveReadingAidPair());
    const segBtn = event.target.closest('[data-aid-mode]');
    if (segBtn) {
      const aid = currentAids.find(
        (item) => item.id === segBtn.dataset.aidId && (item.lang || '') === (segBtn.dataset.aidLang || ''),
      );
      if (aid) setReadingAidMode(aid, segBtn.dataset.aidMode);
      return;
    }
    const toggleBtn = event.target.closest('[data-aid-toggle]');
    if (toggleBtn) {
      const aid = currentAids.find(
        (item) => item.id === toggleBtn.dataset.aidToggle && (item.lang || '') === (toggleBtn.dataset.aidLang || ''),
      );
      if (aid) {
        const next = getReadingAidMode(aid) === 'on' ? 'off' : 'on';
        setReadingAidMode(aid, next);
      }
    }
  });
}

function syncElementHeight(selector, cssVar) {
  const el = $(selector);
  if (!el) return;
  const position = typeof window !== 'undefined' && typeof window.getComputedStyle === 'function'
    ? window.getComputedStyle(el).position
    : '';
  if (position === 'static') {
    document.documentElement.style.setProperty(cssVar, '0px');
    return;
  }
  const h = Math.round(el.getBoundingClientRect().height);
  if (h > 0) document.documentElement.style.setProperty(cssVar, `${h}px`);
}

function syncTopbarHeight() {
  syncElementHeight('.topbar', '--topbar-h');
}

function syncBarHeights() {
  syncTopbarHeight();
  syncElementHeight('#reader-bar', '--reader-bar-h');
  syncElementHeight('#read-player', '--read-player-h');
}

window.addEventListener('resize', syncBarHeights);
if (typeof ResizeObserver !== 'undefined') {
  const barTargets = [
    ['.topbar', '--topbar-h'],
    ['#reader-bar', '--reader-bar-h'],
    ['#read-player', '--read-player-h'],
  ];
  const barObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const target = entry.target;
      const match = barTargets.find(([sel]) => $(sel) === target);
      if (match) syncElementHeight(match[0], match[1]);
    }
  });
  for (const [sel] of barTargets) {
    const el = $(sel);
    if (el) barObserver.observe(el);
  }
}
syncBarHeights();
$('#font-up').addEventListener('click', () => savePref('size', Math.min(prefs.size + 1, 26)));
$('#font-down').addEventListener('click', () => savePref('size', Math.max(prefs.size - 1, 15)));
$('#btn-import').addEventListener('click', () => openImport());
$('#btn-settings').addEventListener('click', openSettings);

const pairBase = $('#pair-base');
const pairTarget = $('#pair-target');
const pairSwap = $('#pair-swap');

let inFlightPairValues = null;

async function performPairSwitch(nextPair) {
  const controls = [pairBase, pairTarget, pairSwap].filter(Boolean);
  if (controls.some((el) => isAriaDisabled(el))) return;
  inFlightPairValues = {
    base: pairBase?.value ?? null,
    target: pairTarget?.value ?? null,
  };
  controls.forEach((el) => setAriaDisabled(el, true, { busy: true }));
  try {
    invalidateImportOptions();
    await switchLanguagePair(nextPair);
    toast(`Switched to ${pairLabel()}`);
  } catch (err) {
    toast(err.message, 'err');
    syncLanguageLabels();
  } finally {
    inFlightPairValues = null;
    controls.forEach((el) => setAriaDisabled(el, false, { busy: false }));
  }
}

if (pairBase && pairTarget) {
  pairBase.addEventListener('change', () => {
    if (isAriaDisabled(pairBase) || isAriaDisabled(pairTarget)) {
      pairBase.value = inFlightPairValues?.base ?? pairBase.dataset.current ?? baseCode();
      return;
    }
    const prevBase = pairBase.dataset.current || baseCode();
    const nextBase = pairBase.value;
    let nextTarget = pairTarget.value;
    if (nextBase === nextTarget) {
      nextTarget = prevBase;
      pairTarget.value = nextTarget;
    }
    if (nextBase && nextTarget && nextBase !== nextTarget) {
      performPairSwitch(`${nextBase}-${nextTarget}`);
    }
  });
  pairTarget.addEventListener('change', () => {
    if (isAriaDisabled(pairTarget) || isAriaDisabled(pairBase)) {
      pairTarget.value = inFlightPairValues?.target ?? pairTarget.dataset.current ?? targetCode();
      return;
    }
    const prevTarget = pairTarget.dataset.current || targetCode();
    const nextTarget = pairTarget.value;
    let nextBase = pairBase.value;
    if (nextTarget === nextBase) {
      nextBase = prevTarget;
      pairBase.value = nextBase;
    }
    if (nextBase && nextTarget && nextBase !== nextTarget) {
      performPairSwitch(`${nextBase}-${nextTarget}`);
    }
  });
}

if (pairSwap) {
  pairSwap.addEventListener('click', () => {
    if (isAriaDisabled(pairSwap)) return;
    const curBase = pairBase ? pairBase.value : baseCode();
    const curTarget = pairTarget ? pairTarget.value : targetCode();
    if (curBase && curTarget && curBase !== curTarget) {
      performPairSwitch(`${curTarget}-${curBase}`);
    }
  });
}

onPairChanged(() => {
  resetCardsState();
  invalidateImportOptions();
  invalidateLibraryCache();
  invalidatePaletteCache();
  syncLanguageLabels();
  renderReaderAids();
  applyPrefs();
  refreshVoices();
  if (location.hash.startsWith('#/read/')) {
    location.hash = '#/library';
  } else {
    route();
  }
});

onReaderPairChanged(() => {
  syncLanguageLabels();
  renderReaderAids();
  applyPrefs();
});

onVocabChanged(() => {
  invalidateGlossary();
  invalidatePaletteCache('words');
});
onLibraryChanged(() => invalidatePaletteCache('lessons'));

$('#reader-back').addEventListener('click', async () => {
  const slug = location.hash.replace('#/read/', '');
  await saveProgress(decodeURIComponent(slug), false);
  location.hash = '#/library';
});

$('#btn-read-aloud').addEventListener('click', toggleReading);

window.addEventListener('beforeunload', () => {
  if (location.hash.startsWith('#/read/')) {
    const slug = decodeURIComponent(location.hash.replace('#/read/', ''));
    const payload = currentReaderProgress(slug);
    if (payload) {
      navigator.sendBeacon?.(`/api/article/${encodeURIComponent(slug)}/progress`,
        new Blob([JSON.stringify(payload)], { type: 'application/json' }));
    }
  }
});

$$('.theme-switch button').forEach((button) =>
  button.addEventListener('click', () => savePref('theme', button.dataset.themeSet)));

installGlobalErrorHandlers('ui');
registerPaletteActions({ openImport, openSettings, openCardsWithQuery, openShortcuts: openShortcutsModal });
initSpeech();
initOverlays();
initJobs();
applyPrefs();
const initialPairId = getLanguagePair().id;
const initialLlmReady = Boolean(statusInfo?.llm?.ready);
const initialHasIpa = activeReadingAids().some((aid) => aid.id === 'ipa');

const statusReady = refreshDuePill();
route();
statusReady.finally(() => {
  if (statusInfo?.tts) {
    syncTtsConfig(statusInfo.tts);
    const ttsProvider = statusInfo.tts.provider || 'browser';
    if (ttsProvider !== 'browser' && ttsProvider !== 'browser_neural' && statusInfo.tts.ready) {
      api('/api/tts/voices')
        .then((voicesPayload) => {
          if (voicesPayload) syncTtsConfig(voicesPayload);
        })
        .catch((err) => {
          logWarn('ui', 'Failed to fetch TTS voices on startup', err);
        });
    }
  }
  syncLanguageLabels();
  renderReaderAids();
  applyPrefs();
  refreshVoices();
  const hydratedPairId = getLanguagePair().id;
  const hydratedLlmReady = Boolean(statusInfo?.llm?.ready);
  const hydratedHasIpa = activeReadingAids().some((aid) => aid.id === 'ipa');
  if (hydratedPairId !== initialPairId) {
    invalidateLibraryCache();
    invalidatePaletteCache();
    route();
  } else if (hydratedLlmReady !== initialLlmReady && (location.hash === '' || location.hash === '#/library')) {
    if ($('#onboarding-strip')) {
      viewLibrary({ backgroundRefresh: true });
    }
  } else if (hydratedHasIpa && !initialHasIpa && location.hash.startsWith('#/read/')) {
    const slug = decodeURIComponent(location.hash.replace('#/read/', ''));
    if (slug) hydrateInlineIpaCues(slug);
  }
});
setInterval(refreshDuePill, 60000);
connectJobStream();
