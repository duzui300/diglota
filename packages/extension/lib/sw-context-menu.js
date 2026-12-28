/**
 * Context-menu registration and right-click weave flow for the service worker.
 */

import { createApiClient } from '../vendor/api.js';
import { logWarn } from '../vendor/diag.js';
import { cleanJobTitle } from '../vendor/job-card.js';
import { isActiveJobStatus } from '../vendor/job-status.js';
import { countSelectionWords } from '../vendor/text-utils.js';
import { reconcileChoiceLevel } from '../vendor/weave-controls.js';
import { capSourceUrl, capTextWithMeta, capTitleHint } from './payload.js';
import { isWeaveReady, MIN_SELECTION_WORDS, STORAGE_KEYS, targetLabelFromStatus } from './contracts.js';
import { submitImportAndTrack } from './import-pipeline.js';
import { CAPTURE_MODES, runCaptureBridge } from './capture-bridge.js';

export const MENU_PAGE = 'diglota-weave-page';
export const MENU_SELECTION = 'diglota-weave-selection';

export function registerContextMenus(chromeApi) {
  chromeApi.contextMenus.removeAll(() => {
    chromeApi.contextMenus.create({
      id: MENU_PAGE,
      title: 'Weave this page in Diglota',
      contexts: ['page'],
    });
    chromeApi.contextMenus.create({
      id: MENU_SELECTION,
      title: 'Weave selection in Diglota',
      contexts: ['selection'],
    });
  });
}

async function buildSelectionBody({ chromeApi, info, tab, choice, notify, logWarnImpl }) {
  let selectionText = '';
  let usedLiveSelection = false;
  try {
    const target = { tabId: tab.id };
    if (typeof info.frameId === 'number') {
      target.frameIds = [info.frameId];
    }
    const liveText = await runCaptureBridge(chromeApi, target, CAPTURE_MODES.READ_SELECTION);
    if (typeof liveText === 'string') {
      selectionText = liveText;
      usedLiveSelection = true;
    }
  } catch (err) {
    logWarnImpl('sw', 'Selection script injection failed; falling back to context menu text', err);
  }
  if (!usedLiveSelection && info.selectionText) {
    selectionText = String(info.selectionText);
  }
  const wordCount = countSelectionWords(selectionText);
  if (wordCount < MIN_SELECTION_WORDS) {
    await notify(
      `diglota-short-selection:${Date.now()}`,
      'Selection too short to weave',
      `Select at least ${MIN_SELECTION_WORDS} words (currently ${wordCount}), or weave the whole page.`,
    );
    return null;
  }
  const capped = capTextWithMeta(selectionText);
  return {
    body: {
      text: capped.text,
      source_url: capSourceUrl(tab.url),
      title_hint: capTitleHint(tab.title),
      level: choice.level,
      ratio: choice.ratio,
      weave: choice.weave,
    },
    truncated: capped.truncated,
  };
}

async function buildPageBody({ chromeApi, tab, choice, notify }) {
  let captured;
  try {
    captured = await runCaptureBridge(chromeApi, { tabId: tab.id }, CAPTURE_MODES.CAPTURE);
  } catch (err) {
    await notify(
      `diglota-capture-err:${Date.now()}`,
      'Cannot capture this page',
      String(err?.message || 'Browser blocked script injection on this tab.'),
    );
    return null;
  }

  if (!captured || !captured.ok) {
    await notify(
      `diglota-capture-fail:${Date.now()}`,
      'Cannot capture this page',
      captured?.reason || 'No readable content found.',
    );
    return null;
  }

  const useHtml = Boolean(captured.html);
  const cappedFallback = useHtml ? { text: null, truncated: false } : capTextWithMeta(captured.fallbackText);
  return {
    body: {
      html: useHtml ? captured.html : null,
      text: cappedFallback.text,
      source_url: capSourceUrl(captured.url),
      title_hint: capTitleHint(captured.title || tab.title),
      level: choice.level,
      ratio: choice.ratio,
      weave: choice.weave,
    },
    truncated: Boolean(captured.truncated || cappedFallback.truncated),
  };
}

export function createContextMenuWeaveHandler({
  chromeApi,
  jobsManager,
  createApiClientImpl = createApiClient,
  submitImportAndTrackImpl = submitImportAndTrack,
  logWarnImpl = logWarn,
}) {
  return async function handleContextMenuWeave(info, tab) {
    if (!tab || typeof tab.id !== 'number') return;

    const found = await jobsManager.discoverCurrentServer();
    if (!found.ok || !found.baseUrl) {
      if (found.code === 'origin_refused') {
        await jobsManager.notify(
          `diglota-origin-refused:${Date.now()}`,
          'Diglota refused this extension',
          'Add your extension ID to DIGLOT_ALLOWED_EXTENSION_IDS in Diglota.',
        );
        return;
      }
      await jobsManager.notify(
        `diglota-offline:${Date.now()}`,
        'Diglota is not running',
        'Start Diglota on this computer, then try weaving this page again.',
      );
      return;
    }

    if (!isWeaveReady(found.status)) {
      await jobsManager.notify(
        `diglota-nollm:${Date.now()}`,
        'Connect an AI model in Diglota',
        'Open Diglota Settings and configure a model before weaving pages.',
      );
      return;
    }

    const choice = await jobsManager.getSavedChoice();
    const targetLabel = targetLabelFromStatus(found.status);
    const activePair = found.status?.active_pair || found.status?.language_pair || null;
    const client = createApiClientImpl({ baseUrl: found.baseUrl });

    const options = await client('/api/import/options').catch((err) => {
      logWarnImpl('sw', 'Failed to load import options before context-menu weave', err);
      return null;
    });
    if (options && Array.isArray(options.levels) && options.levels.length > 0) {
      const { changed } = reconcileChoiceLevel(choice, options);
      if (changed && typeof jobsManager.writeStorage === 'function') {
        await jobsManager.writeStorage({ [STORAGE_KEYS.choice]: { ...choice } }).catch((err) => {
          logWarnImpl('sw', 'Failed to persist reconciled weave choice', err);
        });
      }
    }

    const built = info.menuItemId === MENU_SELECTION
      ? await buildSelectionBody({ chromeApi, info, tab, choice, notify: jobsManager.notify, logWarnImpl })
      : await buildPageBody({ chromeApi, tab, choice, notify: jobsManager.notify });
    if (!built) return;
    const { body, truncated } = built;

    let result;
    try {
      result = await submitImportAndTrackImpl({
        apiClient: client,
        body,
        titleFallback: 'Current page',
        activePair,
        baseUrl: found.baseUrl,
        targetLabel,
        trackJob: (job, opts) => jobsManager.trackJob(job, opts),
        logScope: 'sw',
      });
    } catch (err) {
      await jobsManager.notify(
        `diglota-submit-err:${Date.now()}`,
        'Could not start weave',
        String(err?.message || err).slice(0, 160),
      );
      return;
    }

    const { job } = result;
    if (isActiveJobStatus(job.status)) {
      const title = cleanJobTitle(job.title || body.title_hint || 'Current page').slice(0, 120);
      const message = truncated
        ? `${title} (truncated due to length)`
        : title;
      await jobsManager.notify(
        `diglota-started:${job.id}`,
        'Weaving in Diglota',
        message,
      );
    }
  };
}
