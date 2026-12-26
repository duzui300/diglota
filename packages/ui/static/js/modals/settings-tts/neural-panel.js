import { $, escapeHtml } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { runFocusPreservingAction } from '../../lib/busy-action.js';
import {
  ESTIMATED_MODEL_SIZE_MB,
  cancelBrowserNeuralDownload,
  clearBrowserNeuralCache,
  defaultKokoroVoiceForLang,
  getBrowserNeuralState,
  isBrowserNeuralSupported,
  preloadBrowserNeuralModel,
} from '../../lib/browser-neural-tts.js';
import { baseCode, targetCode } from '../../lib/language.js';
import { clearPrefetchCache } from '../../lib/speech.js';

export function focusElementIfVisible(el) {
  if (!el || el.hidden || typeof el.focus !== 'function') return false;
  el.focus();
  return true;
}

export function getKokoroPairSupport(pair) {
  const tCode = String(targetCode(pair) || '').trim().toLowerCase();
  const bCode = String(baseCode(pair) || '').trim().toLowerCase();
  const targetSupported = Boolean(defaultKokoroVoiceForLang(tCode));
  const baseSupported = Boolean(defaultKokoroVoiceForLang(bCode));
  return {
    targetCode: tCode,
    baseCode: bCode,
    targetSupported,
    baseSupported,
    anySupported: targetSupported || baseSupported,
    needsEspeak: (targetSupported && tCode !== 'en') || (baseSupported && bCode !== 'en'),
  };
}

function deriveNeuralStatusText(st, { unsupported, downloading, cached, pct }) {
  if (unsupported) {
    return st.error || 'This browser does not support Web Workers or WebAssembly.';
  }
  if (downloading) {
    const fileSuffix = st.file ? ` · ${st.file}` : '';
    return `Downloading Kokoro ONNX model (${pct}%)${fileSuffix}…`;
  }
  if (cached) {
    const devSuffix = st.device ? ` (${st.device.toUpperCase()})` : '';
    return `Kokoro ONNX model is cached in this browser for offline neural speech${devSuffix}.`;
  }
  if (st.status === 'error') {
    return `Download failed: ${st.error || 'check your connection'}`;
  }
  return `Zero-setup neural voices for English, Spanish, French, Hindi, Italian, and Portuguese running locally in a Web Worker (~${ESTIMATED_MODEL_SIZE_MB} MB one-time download, cached in browser).`;
}

export function deriveNeuralPanelState(
  state,
  { supported = isBrowserNeuralSupported(), pairSupported = true } = {},
) {
  const st = state || {};
  const downloading = st.status === 'downloading';
  const cached = st.status === 'ready' || Boolean(st.cached);
  const unsupported = !supported || st.status === 'unsupported';
  const pct = cached ? 100 : Math.round(Number(st.progress) || 0);
  const statusText = deriveNeuralStatusText(st, { unsupported, downloading, cached, pct });

  return {
    downloading,
    cached,
    unsupported,
    pct,
    statusText,
    showProgress: downloading || cached,
    hideDownload: downloading || cached || unsupported || !pairSupported,
    hideCancel: !downloading,
    hideClear: !cached,
    hideFallback: !(unsupported || st.status === 'error' || !pairSupported),
  };
}

export function browserNeuralPanelHtml(provider, pair) {
  const hidden = provider !== 'browser_neural';
  const { anySupported } = getKokoroPairSupport(pair);
  const panel = deriveNeuralPanelState(getBrowserNeuralState(), { pairSupported: anySupported });

  return `
    <div id="settings-tts-browser-neural-panel" class="settings-browser-neural" ${hidden ? 'hidden' : ''}>
      <div class="settings-neural-head">
        <span class="small" id="settings-tts-neural-status" role="status" aria-live="polite">${escapeHtml(panel.statusText)}</span>
      </div>
      <div class="settings-neural-progress-wrap" id="settings-tts-neural-progress-wrap" ${panel.showProgress ? '' : 'hidden'}>
        <div class="settings-neural-progress-bar" role="progressbar" aria-label="Kokoro model download progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${panel.pct}">
          <div class="settings-neural-progress-fill" id="settings-tts-neural-progress-fill" style="width:${panel.pct}%"></div>
        </div>
      </div>
      <div class="row" style="margin-top:8px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-neural-download" ${panel.hideDownload ? 'hidden' : ''}>Download model (~${ESTIMATED_MODEL_SIZE_MB} MB)</button>
        <button type="button" class="btn ghost sm" id="settings-tts-neural-cancel" ${panel.hideCancel ? 'hidden' : ''}>Cancel download</button>
        <button type="button" class="btn ghost sm" id="settings-tts-neural-clear" ${panel.hideClear ? 'hidden' : ''}>Clear model cache</button>
        <button type="button" class="btn ghost sm" id="settings-tts-neural-fallback" ${panel.hideFallback ? 'hidden' : ''}>Switch to Browser Web Speech</button>
      </div>
    </div>`;
}

function restoreNeuralFocus(active, buttons, panel) {
  if (!active) return;
  const { dlBtn, cancelBtn, clearBtn, fbBtn } = buttons;
  if (active === dlBtn && panel.hideDownload) {
    focusElementIfVisible(cancelBtn) || focusElementIfVisible(clearBtn) || focusElementIfVisible(fbBtn);
  } else if (active === cancelBtn && panel.hideCancel) {
    focusElementIfVisible(dlBtn) || focusElementIfVisible(clearBtn) || focusElementIfVisible(fbBtn);
  } else if (active === clearBtn && panel.hideClear) {
    focusElementIfVisible(dlBtn) || focusElementIfVisible(fbBtn);
  } else if (active === fbBtn && panel.hideFallback) {
    focusElementIfVisible(dlBtn) || focusElementIfVisible($('#settings-tts-presets [data-tts-preset="browser"]'));
  }
}

export function syncNeuralPanel(
  st = getBrowserNeuralState(),
  { selectedProvider = '', syncStatusChip = null, pair = undefined } = {},
) {
  const statusEl = $('#settings-tts-neural-status');
  const progWrap = $('#settings-tts-neural-progress-wrap');
  const progFill = $('#settings-tts-neural-progress-fill');
  const progBar = progWrap?.querySelector?.('[role="progressbar"]');
  const buttons = {
    dlBtn: $('#settings-tts-neural-download'),
    cancelBtn: $('#settings-tts-neural-cancel'),
    clearBtn: $('#settings-tts-neural-clear'),
    fbBtn: $('#settings-tts-neural-fallback'),
  };
  const { anySupported } = getKokoroPairSupport(pair);
  const panel = deriveNeuralPanelState(st, { pairSupported: anySupported });

  if (statusEl) statusEl.textContent = panel.statusText;
  const active = typeof document !== 'undefined' ? document.activeElement : null;

  if (progWrap) progWrap.hidden = !panel.showProgress;
  if (progFill) progFill.style.width = `${panel.pct}%`;
  if (progBar) progBar.setAttribute('aria-valuenow', String(panel.pct));
  if (buttons.dlBtn) buttons.dlBtn.hidden = panel.hideDownload;
  if (buttons.cancelBtn) buttons.cancelBtn.hidden = panel.hideCancel;
  if (buttons.clearBtn) buttons.clearBtn.hidden = panel.hideClear;
  if (buttons.fbBtn) buttons.fbBtn.hidden = panel.hideFallback;

  restoreNeuralFocus(active, buttons, panel);
  if (selectedProvider === 'browser_neural' && typeof syncStatusChip === 'function') {
    syncStatusChip({ neuralState: st });
  }
}

export function wireNeuralModelControls({ selectPresetById, getCurrentPair }) {
  const dlBtn = $('#settings-tts-neural-download');
  if (dlBtn) {
    dlBtn.addEventListener('click', async () => {
      try {
        const { needsEspeak } = getKokoroPairSupport(getCurrentPair?.());
        await preloadBrowserNeuralModel({ preloadEspeak: needsEspeak });
        toast('Kokoro ONNX model downloaded and cached.', 'ok');
      } catch (err) {
        if (err?.name !== 'AbortError') {
          toast(err?.message || 'Model download failed.', 'err');
        }
      }
    });
  }
  const cancelBtn = $('#settings-tts-neural-cancel');
  if (cancelBtn) {
    cancelBtn.addEventListener('click', () => {
      cancelBrowserNeuralDownload();
      toast('Model download canceled.');
    });
  }
  const clearNeuralBtn = $('#settings-tts-neural-clear');
  if (clearNeuralBtn) {
    clearNeuralBtn.addEventListener('click', async () => {
      await runFocusPreservingAction(clearNeuralBtn, async () => {
        await clearBrowserNeuralCache();
        clearPrefetchCache();
        toast('Cleared cached Kokoro ONNX model.');
      });
    });
  }
  const fallbackBtn = $('#settings-tts-neural-fallback');
  if (fallbackBtn) {
    fallbackBtn.addEventListener('click', () => {
      selectPresetById('browser');
      toast('Switched to Browser Web Speech.');
    });
  }
}
