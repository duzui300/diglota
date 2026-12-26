import { $, announce } from '../../lib/dom.js';
import { logWarn } from '../../lib/diag.js';
import { defaultKokoroVoiceForLang, synthesizeBrowserNeural } from '../../lib/browser-neural-tts.js';
import { baseCode, baseName, pickVoiceFor, targetCode, targetName } from '../../lib/language.js';
import { speak } from '../../lib/speech.js';
import { TTS_SAMPLES } from './presets.js';
import { readImmediateBrowserVoices } from './voices.js';

let activePreviewAudio = null;
let activePreviewUrl = '';

export function stopPreviewAudio() {
  const audio = activePreviewAudio;
  const url = activePreviewUrl;
  activePreviewAudio = null;
  activePreviewUrl = '';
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
  stopPreviewAudio();
  const originalLabel = triggerBtn ? triggerBtn.textContent : 'Test voice';
  if (triggerBtn) {
    triggerBtn.disabled = true;
    triggerBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span> testing…';
  }
  if (resultEl) {
    resultEl.hidden = false;
    resultEl.className = 'settings-test-result';
    resultEl.textContent = pendingText;
  }
  try {
    const loaded = await loadBlob();
    const blob = (loaded && typeof loaded === 'object' && 'blob' in loaded) ? loaded.blob : loaded;
    const url = URL.createObjectURL(blob);
    stopPreviewAudio();
    const audio = new Audio(url);
    activePreviewAudio = audio;
    activePreviewUrl = url;
    const clearActive = () => {
      if (activePreviewAudio === audio) {
        activePreviewAudio = null;
        activePreviewUrl = '';
      }
      try { URL.revokeObjectURL(url); } catch {}
    };
    audio.onended = () => {
      clearActive();
      announce(endedAnnouncement, { politeness: 'polite' });
    };
    audio.onerror = () => {
      clearActive();
      announce(errorAnnouncement, { politeness: 'assertive' });
    };
    await audio.play().catch((err) => {
      logWarn('settings-tts', playbackWarnMessage, err);
    });
    if (resultEl) {
      resultEl.className = 'settings-test-result ok';
      resultEl.textContent = formatSuccess(loaded);
    }
  } catch (err) {
    logWarn('settings-tts', 'Voice preview failed', err);
    const errText = err?.message || fallbackError;
    if (resultEl) {
      resultEl.className = 'settings-test-result err';
      resultEl.textContent = `✗ ${errText}`;
    }
    announce(errText, { politeness: 'assertive' });
  } finally {
    if (triggerBtn) {
      triggerBtn.disabled = false;
      triggerBtn.textContent = originalLabel;
    }
  }
}

export function previewBrowserRole({ role, currentPair, chosenVoice, langLabel, sampleText, ttsTestResult }) {
  stopPreviewAudio();
  // Ephemeral preview: do NOT call setVoiceOverride() or mutate localStorage.
  const { voices } = readImmediateBrowserVoices();
  const resolvedVoice = chosenVoice ? pickVoiceFor(voices, role, chosenVoice, currentPair) : undefined;
  const voiceLabel = resolvedVoice?.name
    ? ` — ${resolvedVoice.name}`
    : (chosenVoice ? ` — ${chosenVoice}` : '');
  ttsTestResult.hidden = false;
  ttsTestResult.className = 'settings-test-result';
  ttsTestResult.textContent = `Testing ${langLabel} voice${voiceLabel}…`;
  speak(sampleText, {
    role,
    pair: currentPair,
    provider: 'browser',
    voiceOverride: chosenVoice ? (resolvedVoice || null) : undefined,
    onStart: (utterance) => {
      const activeName = utterance?.voice?.name ? ` — ${utterance.voice.name}` : voiceLabel;
      ttsTestResult.hidden = false;
      ttsTestResult.className = 'settings-test-result ok';
      ttsTestResult.textContent = `✓ Playing ${langLabel} voice${activeName}`;
    },
    onEnd: (utterance) => {
      const activeName = utterance?.voice?.name ? ` — ${utterance.voice.name}` : voiceLabel;
      ttsTestResult.hidden = false;
      ttsTestResult.className = 'settings-test-result ok';
      ttsTestResult.textContent = `✓ Played ${langLabel} voice${activeName}`;
    },
    onError: (_code, message) => {
      ttsTestResult.hidden = false;
      ttsTestResult.className = 'settings-test-result err';
      const errText = message || 'Browser speech playback failed.';
      ttsTestResult.textContent = `✗ ${errText}`;
      announce(errText, { politeness: 'assertive' });
    },
  });
}

export async function previewBrowserNeuralRole({ chosenVoice, langCode, langLabel, sampleText, triggerBtn, ttsTestResult }) {
  await playPreviewBlob({
    triggerBtn,
    resultEl: ttsTestResult,
    pendingText: `Synthesizing ${langLabel} sample locally…`,
    loadBlob: async () => {
      const started = performance.now();
      const blob = await synthesizeBrowserNeural(sampleText, { voice: chosenVoice, lang: langCode });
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
    loadBlob: async () => {
      const payload = {
        provider,
        base_url: $('#set-tts-base-url')?.value.trim() || null,
        model: $('#set-tts-model')?.value.trim() || null,
        role,
        voice: chosenVoice || null,
        lang: langCode,
        text: sampleText,
      };
      const typedKey = $('#set-tts-key')?.value.trim();
      if (typedKey) payload.api_key = typedKey;

      const res = await fetch('/api/tts/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
        body: JSON.stringify(payload),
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

export function wireVoicePreviewControls({ getSelectedProvider, getCurrentPair, ttsTestResult }) {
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
    const sampleText = TTS_SAMPLES[langCode] || TTS_SAMPLES.en;

    if (provider === 'browser' || (provider === 'browser_neural' && !defaultKokoroVoiceForLang(langCode))) {
      previewBrowserRole({ role, currentPair, chosenVoice, langLabel, sampleText, ttsTestResult });
      return;
    }
    if (provider === 'browser_neural') {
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
    await runRemoteTtsTest(provider, role, chosenVoice, langCode, sampleText, triggerBtn || ttsTestBtn, ttsTestResult);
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
