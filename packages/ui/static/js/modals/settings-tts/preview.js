import { $, announce } from '../../lib/dom.js';
import { runFocusPreservingAction } from '../../lib/busy-action.js';
import { logWarn } from '../../lib/diag.js';
import { synthesizeBrowserNeural } from '../../lib/browser-neural-tts.js';
import { baseCode, baseName, listVoicesFor, pickVoiceFor, targetCode, targetName } from '../../lib/language.js';
import { effectiveProviderForRole, speak } from '../../lib/speech.js';
import { TTS_SAMPLES, setTtsTestResult } from './presets.js';
import { readImmediateBrowserVoices } from './voices.js';

let activePreviewAudio = null;
let activePreviewUrl = '';
let activePreviewController = null;
let previewGeneration = 0;

function isAbortError(err) {
  return Boolean(err && (err.name === 'AbortError' || err.code === 'ABORT_ERR'));
}

export function stopPreviewAudio() {
  previewGeneration += 1;
  const controller = activePreviewController;
  const audio = activePreviewAudio;
  const url = activePreviewUrl;
  activePreviewController = null;
  activePreviewAudio = null;
  activePreviewUrl = '';
  if (controller) {
    try { controller.abort(); } catch {}
  }
  if (audio) {
    audio.onended = null;
    audio.onerror = null;
    try { audio.pause?.(); } catch {}
  }
  if (url) {
    try { URL.revokeObjectURL(url); } catch {}
  }
}

export async function playPreviewBlob({
  triggerBtn = null,
  resultEl = null,
  pendingText = 'Synthesizing sample…',
  loadBlob,
  formatSuccess = () => '✓ Sample synthesized',
  endedAnnouncement = 'Voice sample playback finished.',
  errorAnnouncement = 'Voice sample playback failed.',
  playbackWarnMessage = 'Voice sample playback failed',
  fallbackError = 'Voice test failed.',
}) {
  const originalLabel = triggerBtn ? triggerBtn.textContent : 'Test voice';
  await runFocusPreservingAction(
    triggerBtn,
    async () => {
      stopPreviewAudio();
      const generation = previewGeneration;
      const controller = typeof AbortController === 'function' ? new AbortController() : null;
      activePreviewController = controller;
      const isStale = () => generation !== previewGeneration || Boolean(controller?.signal?.aborted);
      if (resultEl) {
        setTtsTestResult(resultEl, pendingText, { politeness: 'polite' });
      }
      try {
        const loaded = await loadBlob({ signal: controller?.signal });
        if (isStale()) return;
        const blob = (loaded && typeof loaded === 'object' && 'blob' in loaded) ? loaded.blob : loaded;
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        activePreviewAudio = audio;
        activePreviewUrl = url;
        const clearActive = () => {
          if (activePreviewAudio !== audio) return;
          activePreviewAudio = null;
          activePreviewUrl = '';
          try { URL.revokeObjectURL(url); } catch {}
        };
        audio.onended = () => {
          clearActive();
          announce(endedAnnouncement, { politeness: 'polite' });
        };
        audio.onerror = (event) => {
          clearActive();
          if (isStale()) return;
          const mediaErr = audio.error || event?.error || new Error(errorAnnouncement || fallbackError);
          logWarn('settings-tts', playbackWarnMessage, mediaErr);
          const errText = errorAnnouncement || fallbackError;
          if (resultEl) {
            setTtsTestResult(resultEl, `✗ ${errText}`, { kind: 'err', politeness: 'assertive', spokenText: errText });
          } else {
            announce(errText, { politeness: 'assertive' });
          }
        };
        try {
          await audio.play();
        } catch (playErr) {
          audio.onended = null;
          audio.onerror = null;
          try { audio.pause?.(); } catch {}
          clearActive();
          if (isStale() || isAbortError(playErr)) return;
          logWarn('settings-tts', playbackWarnMessage, playErr);
          const errText = playErr?.message || errorAnnouncement || fallbackError;
          if (resultEl) {
            setTtsTestResult(resultEl, `✗ ${errText}`, { kind: 'err', politeness: 'assertive', spokenText: errText });
          }
          return;
        }
        if (isStale()) {
          audio.onended = null;
          audio.onerror = null;
          try { audio.pause?.(); } catch {}
          clearActive();
          return;
        }
        if (resultEl) {
          setTtsTestResult(resultEl, formatSuccess(loaded), { kind: 'ok', politeness: 'polite' });
        }
      } catch (err) {
        if (isStale() || isAbortError(err)) return;
        logWarn('settings-tts', 'Voice preview failed', err);
        const errText = err?.message || fallbackError;
        setTtsTestResult(resultEl, `✗ ${errText}`, { kind: 'err', politeness: 'assertive', spokenText: errText });
      } finally {
        if (activePreviewController === controller) {
          activePreviewController = null;
        }
      }
    },
    { busyHtml: '<span class="spinner" aria-hidden="true"></span> testing…', restoreLabel: originalLabel },
  );
}

export function previewBrowserRole({ role, currentPair, chosenVoice, langLabel, sampleText, ttsTestResult }) {
  stopPreviewAudio();
  // Ephemeral preview: do NOT call setVoiceOverride() or mutate localStorage.
  const { voices } = readImmediateBrowserVoices();
  const resolvedVoice = chosenVoice
    ? pickVoiceFor(voices, role, chosenVoice, currentPair)
    : (listVoicesFor(voices, role, { pair: currentPair })[0] || null);
  const voiceLabel = resolvedVoice?.name
    ? ` — ${resolvedVoice.name}`
    : (chosenVoice ? ` — ${chosenVoice}` : '');
  setTtsTestResult(ttsTestResult, `Testing ${langLabel} voice${voiceLabel}…`, { politeness: null });
  speak(sampleText, {
    role,
    pair: currentPair,
    provider: 'browser',
    voiceOverride: resolvedVoice || null,
    onStart: (utterance) => {
      const activeName = utterance?.voice?.name ? ` — ${utterance.voice.name}` : voiceLabel;
      setTtsTestResult(ttsTestResult, `✓ Playing ${langLabel} voice${activeName}`, { kind: 'ok', politeness: null });
    },
    onEnd: (utterance) => {
      const activeName = utterance?.voice?.name ? ` — ${utterance.voice.name}` : voiceLabel;
      setTtsTestResult(ttsTestResult, `✓ Played ${langLabel} voice${activeName}`, { kind: 'ok', politeness: 'polite' });
    },
    onError: (_code, message) => {
      const errText = message || 'Browser speech playback failed.';
      setTtsTestResult(ttsTestResult, `✗ ${errText}`, { kind: 'err', politeness: 'assertive', spokenText: errText });
    },
  });
}

export async function previewBrowserNeuralRole({ chosenVoice, langCode, langLabel, sampleText, triggerBtn, ttsTestResult }) {
  await playPreviewBlob({
    triggerBtn,
    resultEl: ttsTestResult,
    pendingText: `Synthesizing ${langLabel} sample locally…`,
    loadBlob: async ({ signal } = {}) => {
      const started = performance.now();
      const blob = await synthesizeBrowserNeural(sampleText, { voice: chosenVoice, lang: langCode, signal });
      return { blob, elapsed: Math.round(performance.now() - started) };
    },
    formatSuccess: ({ elapsed }) => `✓ Sample synthesized locally in ${elapsed} ms`,
    endedAnnouncement: `Played ${langLabel} sample.`,
    errorAnnouncement: 'Browser neural sample playback failed.',
    playbackWarnMessage: 'Browser neural voice sample playback failed',
    fallbackError: 'Browser neural synthesis failed.',
  });
}

export async function runRemoteTtsTest(provider, role, chosenVoice, langCode, sampleText, ttsTestBtn, ttsTestResult) {
  await playPreviewBlob({
    triggerBtn: ttsTestBtn,
    resultEl: ttsTestResult,
    pendingText: 'Synthesizing sample…',
    loadBlob: async ({ signal } = {}) => {
      const payload = {
        provider,
        base_url: $('#set-tts-base-url')?.value.trim() || null,
        model: $('#set-tts-model')?.value.trim() || null,
        role,
        voice: chosenVoice ?? null,
        lang: langCode,
        text: sampleText,
      };
      const typedKey = $('#set-tts-key')?.value.trim();
      if (typedKey) payload.api_key = typedKey;

      const res = await fetch('/api/tts/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
        body: JSON.stringify(payload),
        signal,
      });
      if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        let data = null;
        try {
          data = await res.json();
          if (data?.detail) detail = data.detail;
        } catch (err) {
          logWarn('settings-tts', 'Failed to parse TTS test error response', err, { status: res.status });
        }
        const error = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
        error.status = res.status;
        if (data && typeof data === 'object') error.data = data;
        const bodyRequestId = data && typeof data.request_id === 'string' ? data.request_id.trim() : '';
        const headerRequestId = typeof res.headers?.get === 'function'
          ? String(res.headers.get('X-Request-ID') || '').trim()
          : '';
        const requestId = bodyRequestId || headerRequestId;
        if (requestId) error.requestId = requestId;
        throw error;
      }
      return { blob: await res.blob(), latency: res.headers.get('X-TTS-Latency-Ms') };
    },
    formatSuccess: ({ latency }) => `✓ Sample synthesized${latency ? ` in ${latency} ms` : ''}`,
    endedAnnouncement: 'Voice sample playback finished.',
    errorAnnouncement: 'Voice sample playback failed.',
    playbackWarnMessage: 'Voice sample playback failed',
    fallbackError: 'Voice test failed.',
  });
}

export function wireVoicePreviewControls({
  getSelectedProvider,
  getCurrentPair,
  getRemoteVoices = null,
  getSamples = null,
  ttsTestResult,
}) {
  const ttsTestBtn = $('#settings-tts-test');
  const previewRole = async (role, triggerBtn) => {
    if (!ttsTestResult) return;
    const provider = getSelectedProvider();
    const currentPair = getCurrentPair();
    const isBase = role === 'base';
    const selectEl = isBase ? $('#set-tts-base-voice') : $('#set-tts-target-voice');
    const chosenVoice = selectEl?.value || '';
    const langCode = isBase ? baseCode(currentPair) : targetCode(currentPair);
    const langLabel = isBase ? baseName(currentPair) : targetName(currentPair);
    const samples = (typeof getSamples === 'function' ? getSamples() : null) || TTS_SAMPLES;
    const sampleText = samples[langCode] || samples.en || TTS_SAMPLES[langCode] || TTS_SAMPLES.en;
    const effectiveProvider = effectiveProviderForRole(role, currentPair, {
      provider,
      remoteVoices: typeof getRemoteVoices === 'function' ? getRemoteVoices() : [],
    });

    if (effectiveProvider === 'browser') {
      previewBrowserRole({ role, currentPair, chosenVoice, langLabel, sampleText, ttsTestResult });
      return;
    }
    if (effectiveProvider === 'browser_neural') {
      await previewBrowserNeuralRole({
        chosenVoice,
        langCode,
        langLabel,
        sampleText,
        triggerBtn: triggerBtn || ttsTestBtn,
        ttsTestResult,
      });
      return;
    }
    await runRemoteTtsTest(effectiveProvider, role, chosenVoice, langCode, sampleText, triggerBtn || ttsTestBtn, ttsTestResult);
  };

  if (ttsTestBtn && ttsTestResult) {
    ttsTestBtn.addEventListener('click', () => previewRole('target', ttsTestBtn));
  }
  const previewTargetBtn = $('#settings-tts-preview-target');
  if (previewTargetBtn) {
    previewTargetBtn.addEventListener('click', () => previewRole('target', previewTargetBtn));
  }
  const previewBaseBtn = $('#settings-tts-preview-base');
  if (previewBaseBtn) {
    previewBaseBtn.addEventListener('click', () => previewRole('base', previewBaseBtn));
  }
}
