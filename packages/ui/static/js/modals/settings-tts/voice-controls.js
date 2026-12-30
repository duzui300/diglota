import { $ } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { runFocusPreservingAction } from '../../lib/busy-action.js';
import { api } from '../../lib/api.js';
import {
  getPreferOnlineBrowserVoices,
  setPreferOnlineBrowserVoices,
} from '../../lib/language.js';
import { clearPrefetchCache, refreshVoices } from '../../lib/speech.js';
import { DEFAULT_REMOTE_VOICES } from '../../lib/voice-picker.js';
import { isRemoteProvider, setTtsTestResult } from './presets.js';
import {
  populateVoiceSelects,
  providerUsesBrowserVoices,
  readImmediateBrowserVoices,
} from './voices.js';

export function createVoiceProber({ tts, initialPayload, getSelectedProvider, getCurrentPair, syncStatusChip }) {
  let probeSeq = 0;
  let latestProbe = initialPayload || null;
  let remoteVoices = Array.isArray(initialPayload?.voices) ? initialPayload.voices : [];

  const applyProbeResult = async (payload, voices) => {
    latestProbe = payload;
    remoteVoices = voices;
    syncStatusChip();
    await populateVoiceSelects(getSelectedProvider(), {
      tts,
      activePair: getCurrentPair(),
      remoteVoices,
      probe: latestProbe,
      preserveSelection: true,
    });
    return payload;
  };

  const probeCandidateVoices = async (provider, baseUrl, { refresh = true, apiKey = '' } = {}) => {
    const mySeq = ++probeSeq;
    syncStatusChip({ checking: true });
    const body = { provider, refresh: Boolean(refresh) };
    if (baseUrl) body.base_url = baseUrl;
    const trimmedKey = String(apiKey || '').trim();
    if (trimmedKey) body.api_key = trimmedKey;
    try {
      const payload = await api('/api/tts/voices/probe', { method: 'POST', body });
      if (mySeq !== probeSeq || getSelectedProvider() !== provider) return null;
      const voices = Array.isArray(payload?.voices) ? payload.voices : [];
      return applyProbeResult(payload, voices);
    } catch (err) {
      if (mySeq !== probeSeq || getSelectedProvider() !== provider) return null;
      const fallbackProbe = {
        provider,
        ready: Boolean(baseUrl),
        reachable: false,
        fallback_used: true,
        error: err?.message || 'Connection check failed.',
        voices: DEFAULT_REMOTE_VOICES,
      };
      return applyProbeResult(fallbackProbe, DEFAULT_REMOTE_VOICES);
    }
  };

  return {
    probeCandidateVoices,
    getLatestProbe: () => latestProbe,
    getRemoteVoices: () => remoteVoices,
    reset: ({ nextRemoteVoices = remoteVoices, nextLatestProbe = null } = {}) => {
      remoteVoices = nextRemoteVoices;
      latestProbe = nextLatestProbe;
    },
  };
}

export function wireConnectionCheck({ getSelectedProvider, probeCandidateVoices, ttsTestResult }) {
  const checkConnBtn = $('#settings-tts-check-connection');
  if (!checkConnBtn) return;
  checkConnBtn.addEventListener('click', async () => {
    const provider = getSelectedProvider();
    if (!isRemoteProvider(provider)) return;
    await runFocusPreservingAction(
      checkConnBtn,
      async () => {
        const baseUrl = $('#set-tts-base-url')?.value.trim() || '';
        const apiKey = $('#set-tts-key')?.value.trim() || '';
        const res = await probeCandidateVoices(provider, baseUrl, { refresh: true, apiKey });
        if (ttsTestResult && res) {
          if (res.reachable) {
            const lat = Number.isFinite(res.latency_ms) ? ` in ${res.latency_ms} ms` : '';
            const msg = `Connected${lat} (${(res.voices || []).length} voices)`;
            setTtsTestResult(ttsTestResult, `✓ ${msg}`, { kind: 'ok', politeness: 'polite', spokenText: msg });
          } else {
            const errMsg = res.error || 'Endpoint unreachable';
            setTtsTestResult(ttsTestResult, `✗ ${errMsg}`, { kind: 'err', politeness: 'assertive', spokenText: errMsg });
          }
        }
      },
      { busyText: 'Checking…' },
    );
  });
}

export function bindLiveVoicesChanged({
  targetSel,
  getSelectedProvider,
  getCurrentPair = null,
  getRemoteVoices = null,
  onBrowserVoicesChanged,
  onDisconnect,
}) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const onChanged = () => {
    if (!targetSel || targetSel.isConnected === false || $('#set-tts-target-voice') !== targetSel) {
      onDisconnect?.();
      return;
    }
    const provider = getSelectedProvider();
    const usesBrowserVoices = typeof getCurrentPair === 'function'
      ? providerUsesBrowserVoices(provider, getCurrentPair(), getRemoteVoices?.() || [])
      : (provider === 'browser' || provider === 'browser_neural' || provider === 'kokoro');
    if (usesBrowserVoices) {
      onBrowserVoicesChanged();
    }
  };
  synth?.addEventListener?.('voiceschanged', onChanged);
  return {
    onChanged,
    unbind: () => synth?.removeEventListener?.('voiceschanged', onChanged),
  };
}

export function wireVoiceUtilityControls({ tts, getSelectedProvider, getCurrentPair, getRemoteVoices, ttsTestResult }) {
  const preferOnlineToggle = $('#set-tts-prefer-online');
  if (preferOnlineToggle) {
    preferOnlineToggle.checked = getPreferOnlineBrowserVoices();
    preferOnlineToggle.addEventListener('change', () => {
      setPreferOnlineBrowserVoices(preferOnlineToggle.checked);
      refreshVoices();
      const provider = getSelectedProvider();
      const activePair = getCurrentPair();
      const remoteVoices = getRemoteVoices();
      if (providerUsesBrowserVoices(provider, activePair, remoteVoices)) {
        populateVoiceSelects(provider, {
          tts,
          activePair,
          remoteVoices,
          waitForVoices: false,
          preserveSelection: true,
        });
      }
    });
  }

  const refreshVoicesBtn = $('#settings-tts-refresh-voices');
  if (refreshVoicesBtn) {
    refreshVoicesBtn.addEventListener('click', async () => {
      await runFocusPreservingAction(
        refreshVoicesBtn,
        async () => {
          refreshVoices();
          const provider = getSelectedProvider();
          const activePair = getCurrentPair();
          const remoteVoices = getRemoteVoices();
          const voices = await populateVoiceSelects(provider, {
            tts,
            activePair,
            remoteVoices,
            waitForVoices: true,
            preserveSelection: true,
            timeoutMs: 1200,
          });
          if (getSelectedProvider() !== provider || getCurrentPair() !== activePair) return;
          if (ttsTestResult && providerUsesBrowserVoices(provider, activePair, remoteVoices)) {
            const browserVoices = provider === 'browser' ? voices : readImmediateBrowserVoices().voices;
            if (browserVoices.length) {
              const msg = `Found ${browserVoices.length} browser voice${browserVoices.length === 1 ? '' : 's'}.`;
              setTtsTestResult(ttsTestResult, `✓ ${msg}`, { kind: 'ok', politeness: 'polite', spokenText: msg });
            } else {
              const errMsg = 'Browser still reported 0 Web Speech voices.';
              setTtsTestResult(ttsTestResult, `✗ ${errMsg}`, { kind: 'err', politeness: 'assertive', spokenText: errMsg });
            }
          }
        },
        { busyText: 'Refreshing…' },
      );
    });
  }

  const clearCacheBtn = $('#settings-tts-cache-clear');
  if (clearCacheBtn) {
    clearCacheBtn.addEventListener('click', async () => {
      await runFocusPreservingAction(clearCacheBtn, async () => {
        try {
          clearPrefetchCache();
          const res = await api('/api/tts/cache/clear', { method: 'POST' });
          const info = $('#settings-tts-cache-info');
          if (info) info.textContent = '0 clips (0 B)';
          toast(`Cleared ${res.cleared_files || 0} cached audio clips.`);
        } catch (err) {
          toast(err.message, 'err');
        }
      });
    });
  }
}
