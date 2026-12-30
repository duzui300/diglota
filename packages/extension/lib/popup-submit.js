/**
 * Popup weave controls rendering, options retry handling,
 * submit payload building, and submit tracking.
 */

import { $ } from '../vendor/dom.js';
import { runFocusPreservingAction } from '../vendor/busy-action.js';
import { logWarn } from '../vendor/diag.js';
import { bindWeaveControls, renderWeaveControlsHtml, resolveSelectedLevel } from '../vendor/weave-controls.js';
import { capSourceUrl, capText, capTitleHint } from './payload.js';
import {
  ACTIONS,
  DEFAULT_SUBMIT_LABEL,
  isFocusWithin,
  isWeaveReady,
  targetLabelFromStatus,
} from './contracts.js';
import { submitImportAndTrack } from './import-pipeline.js';
import { ensurePopupStore } from './popup-store.js';
import { ensurePopupFeedback } from './popup-feedback.js';

export function createPopupSubmitController({
  store: rawStore = null,
  feedback: rawFeedback = null,
  state = null,
  doc = null,
  win = null,
  sendBg,
  moveFocusIfLost = () => false,
  submitImportAndTrackImpl = submitImportAndTrack,
  onJobsUpdated = () => {},
} = {}) {
  const store = ensurePopupStore(rawStore, state);
  const feedback = ensurePopupFeedback(rawFeedback, { doc, store });
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  let lastSavedChoiceKey = null;

  const choiceKey = (choice) => `${choice?.level ?? ''}|${choice?.ratio ?? ''}|${choice?.weave ?? ''}`;

  const persistChoice = (nextChoice) => {
    store.setChoice(nextChoice);
    lastSavedChoiceKey = choiceKey(nextChoice);
    if (typeof sendBg === 'function') {
      Promise.resolve(sendBg({ action: ACTIONS.SAVE_CHOICE, choice: { ...nextChoice } })).catch((err) => {
        logWarn('popup', 'Failed to persist weave choice', err);
      });
    }
  };

  function updateSubmitEnabled() {
    if (store.isSubmitting()) {
      feedback.syncSubmitButton({ submitting: true });
      return;
    }
    const status = store.getStatus();
    const capture = store.getCapture();
    const inspect = store.getInspect();
    const mode = store.getMode();
    const ready = Boolean(store.getBaseUrl() && isWeaveReady(status));
    let hasContent = false;
    if (mode === 'page') {
      hasContent = Boolean(inspect?.ok && (capture?.html || capture?.fallbackText));
    } else if (mode === 'selection') {
      hasContent = Boolean(inspect?.ok && capture?.selectionText);
    } else {
      hasContent = Boolean((query('#clip-text')?.value || '').trim().length > 0);
    }
    feedback.syncSubmitButton({
      submitting: false,
      disabled: !(ready && hasContent),
      label: DEFAULT_SUBMIT_LABEL,
    });
  }

  function renderWeaveSection({ initialPreview = null } = {}) {
    const host = query('#weave-controls-host');
    const options = store.getOptions();
    if (!host || !options) return;
    const status = store.getStatus();
    const choice = store.getChoice();
    const prevLevel = choice.level;
    const resolvedLevel = resolveSelectedLevel(choice, options);
    const levelReconciled = Boolean(resolvedLevel && resolvedLevel !== prevLevel);
    const targetLabel = targetLabelFromStatus(status);
    const targetLang = status?.language?.target?.code || '';
    host.innerHTML = renderWeaveControlsHtml(options, choice, { targetLabel, targetLang });
    const nextKey = choiceKey(choice);
    if (levelReconciled || (lastSavedChoiceKey !== null && nextKey !== lastSavedChoiceKey)) {
      persistChoice(choice);
    } else if (lastSavedChoiceKey === null) {
      lastSavedChoiceKey = nextKey;
    }
    bindWeaveControls(host, options, choice, {
      targetLang,
      initialPreview: levelReconciled ? null : initialPreview,
      fetchPreview: (body) => store.getApi()('/api/import/preview', { method: 'POST', body }),
      onChange: (nextChoice) => {
        persistChoice(nextChoice);
        updateSubmitEnabled();
      },
    });
  }

  function renderWeaveOptionsError(seq) {
    const host = query('#weave-controls-host');
    if (!host) return;
    const errorMessage = 'Could not load weave options from Diglota.';
    host.innerHTML = `<div class="error-box">
      <p>${errorMessage}</p>
      <div class="row" style="margin-top:8px">
        <button type="button" class="btn sm" id="btn-retry-options">Retry</button>
      </div>
    </div>`;
    feedback.announceNow(errorMessage, { politeness: 'assertive' });
    const retryBtn = query('#btn-retry-options', host);
    if (!retryBtn) return;
    retryBtn.addEventListener('click', () => {
      const api = store.getApi();
      if (!api) return;
      runFocusPreservingAction(retryBtn, async () => {
        try {
          const options = await api('/api/import/options');
          if (seq !== store.getBootSeq()) return;
          store.setOptions(options);
          const focusOnRetry = isFocusWithin(doc, retryBtn);
          if (options) {
            renderWeaveSection();
            if (focusOnRetry) {
              const firstInteractive = query(
                'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
                host,
              );
              firstInteractive?.focus?.();
            }
          } else {
            renderWeaveOptionsError(seq);
            if (focusOnRetry) query('#btn-retry-options', host)?.focus?.();
          }
        } catch (err) {
          logWarn('popup', 'Retry loading import options failed', err);
          if (seq !== store.getBootSeq()) return;
          const focusOnRetry = isFocusWithin(doc, retryBtn);
          renderWeaveOptionsError(seq);
          if (focusOnRetry) query('#btn-retry-options', host)?.focus?.();
        }
      });
    });
  }

  function applyChoicePatch(patch = {}) {
    const src = patch && typeof patch === 'object' ? patch : {};
    const options = store.getOptions();
    const levels = Array.isArray(options?.levels) ? options.levels : [];
    const weaves = Array.isArray(options?.weaves) ? options.weaves : [];
    const minRatio = typeof options?.min_ratio === 'number' ? options.min_ratio : 0.15;
    const maxRatio = typeof options?.max_ratio === 'number' ? options.max_ratio : 0.75;
    const nextChoice = store.getChoice();
    let changed = false;

    const level = typeof src.level === 'string' ? src.level.trim() : '';
    if (level && (!levels.length || levels.some((item) => item?.code === level))) {
      nextChoice.level = level;
      changed = true;
    }
    if (typeof src.ratio === 'number' && Number.isFinite(src.ratio)) {
      nextChoice.ratio = Math.min(maxRatio, Math.max(minRatio, src.ratio));
      changed = true;
    }
    const weave = typeof src.weave === 'string' ? src.weave.trim() : '';
    if (weave && (!weaves.length || weaves.some((item) => item?.code === weave))) {
      nextChoice.weave = weave;
      changed = true;
    }

    if (changed) {
      persistChoice(nextChoice);
      if (options) {
        renderWeaveSection();
      }
    }
    return store.getChoice();
  }

  function buildSubmitBody() {
    const capture = store.getCapture();
    const recovery = store.getRecoveryContext();
    const choice = store.getChoice();
    const mode = store.getMode();
    const rawSourceUrl = mode === 'edit' && recovery ? recovery.sourceUrl : capture?.url;
    const baseFields = {
      source_url: capSourceUrl(rawSourceUrl),
      title_hint: capTitleHint(query('#clip-title')?.value),
      level: choice.level,
      ratio: choice.ratio,
      weave: choice.weave,
    };
    if (mode === 'page' && capture?.html) return { html: capture.html, ...baseFields };
    if (mode === 'page' && capture?.fallbackText) {
      return { text: capText(capture.fallbackText), ...baseFields };
    }
    if (mode === 'selection') return { text: capText(capture?.selectionText) || '', ...baseFields };
    const clipText = query('#clip-text');
    const edited = capText(clipText?.value);
    if (!edited) {
      feedback.showSubmitFieldError(clipText, 'Enter or paste article text before weaving.');
      return null;
    }
    feedback.clearSubmitError({ fieldEl: clipText });
    return { text: edited, ...baseFields };
  }

  async function handleSubmit() {
    const api = store.getApi();
    if (!api) return;
    if (store.isSubmitting() || feedback.isSubmitBusy()) return;
    feedback.clearSubmitError();
    const body = buildSubmitBody();
    if (!body) return;

    store.setSubmitting(true);
    feedback.setSubmitBusy();

    const status = store.getStatus();
    const inspect = store.getInspect();
    const recovery = store.getRecoveryContext();
    const titleFallback = (store.getMode() === 'edit' && recovery?.title) || inspect?.title || 'Current page';
    let result;
    try {
      result = await submitImportAndTrackImpl({
        apiClient: api,
        body,
        titleFallback,
        activePair: status?.active_pair || status?.language_pair || null,
        baseUrl: store.getBaseUrl(),
        targetLabel: targetLabelFromStatus(status),
        logScope: 'popup',
        trackJob: async (job, opts) => {
          const trackRes = await sendBg({
            action: ACTIONS.TRACK_JOB,
            job,
            baseUrl: opts.baseUrl,
            targetLabel: opts.targetLabel,
          });
          return trackRes && Array.isArray(trackRes.jobs) ? trackRes.jobs : null;
        },
        onJobsUpdate: (jobs) => {
          store.setJobs(jobs);
          onJobsUpdated(jobs);
        },
      });
    } catch (err) {
      store.setSubmitting(false);
      feedback.resetSubmitAfterError({ label: DEFAULT_SUBMIT_LABEL });
      feedback.showSubmitError(err?.message || 'Failed to start weave.');
      updateSubmitEnabled();
      return;
    }

    store.setSubmitting(false);
    store.clearRecoveryContext();
    feedback.setSubmitQueued();
    moveFocusIfLost(
      feedback.getSubmitButton(),
      [
        () => query(`[data-job-id="${result.queued.job_id}"] [data-job-cancel]`),
        () => query('[data-job-cancel]'),
        () => query('#btn-open-library'),
      ],
    );
    const reduced = Boolean(win?.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    query('#jobs-section')?.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'nearest' });
  }

  return {
    updateSubmitEnabled,
    renderWeaveSection,
    renderWeaveOptionsError,
    applyChoicePatch,
    buildSubmitBody,
    handleSubmit,
  };
}
