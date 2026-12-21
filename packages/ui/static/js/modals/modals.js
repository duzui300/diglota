import { $, $$, clearFieldError, escapeHtml, safeHttpUrl, setFieldError, syncToggleGroup, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import {
  prefs,
  refreshDuePill,
  savePref,
  statusInfo,
  store,
} from '../lib/state.js';
import {
  baseName,
  getLanguagePair,
  getVoiceOverride,
  getVoiceOverrides,
  listVoicesFor,
  setVoiceOverride,
  syncLanguageLabels,
  targetCode,
  targetLangAttr,
  targetName,
} from '../lib/language.js';
import { ensureVoicesLoaded, refreshVoices, speak, syncTtsConfig } from '../lib/speech.js';
import { closeModal, openModal } from '../components/overlays.js';
import { updateJob } from '../components/jobs.js';
import {
  importChoice,
  importControlsHtml,
  loadImportOptions,
  wireImportControls,
} from '../components/import-controls.js';

let importMode = store.get('importMode', 'link');

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = '';
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function importSourceHtml(prefill, titleHint) {
  const link = importMode === 'link';
  const file = importMode === 'file';
  const paste = importMode === 'paste';
  return `
    <p class="small muted" style="margin-top:0" id="import-lede"></p>
    <div class="chips" id="import-modes" role="group" aria-label="Import source">
      <button type="button" class="choice sm ${link ? 'active' : ''}" data-way="link" aria-pressed="${link ? 'true' : 'false'}">From a link</button>
      <button type="button" class="choice sm ${file ? 'active' : ''}" data-way="file" aria-pressed="${file ? 'true' : 'false'}">From a file</button>
      <button type="button" class="choice sm ${paste ? 'active' : ''}" data-way="paste" aria-pressed="${paste ? 'true' : 'false'}">Paste the text</button>
    </div>
    <div class="field" id="import-link-fields" ${link ? '' : 'hidden'}>
      <label for="import-url">Article URL</label>
      <input type="url" id="import-url" placeholder="https://…" value="${escapeHtml(prefill)}">
      <p class="field-error" id="import-url-error" role="alert" hidden></p>
    </div>
    <div class="field" id="import-file-fields" ${file ? '' : 'hidden'}>
      <label for="import-file-input">Local file <span class="muted">(.epub, .txt, .md)</span></label>
      <div class="dropzone" id="import-dropzone" tabindex="0" role="button" aria-label="Drop or choose an .epub, .txt, or .md file">
        <input type="file" id="import-file-input" accept=".epub,.txt,.md,.markdown,application/epub+zip,text/plain,text/markdown" hidden>
        <div class="dropzone-title">Drop or choose a file (<code>.epub</code>, <code>.txt</code>, <code>.md</code>)</div>
        <div class="small muted" id="import-file-status">Pick a book chapter, plain text, or a ready-made lesson file.</div>
      </div>
      <p class="field-error" id="import-file-error" role="alert" hidden></p>
      <div id="import-diglot-callout" hidden></div>
      <div class="field" id="import-chapter-field" hidden style="margin-top:12px">
        <label for="import-chapter">Chapter</label>
        <select id="import-chapter"></select>
        <p class="small muted" id="import-chapter-preview" style="margin:6px 0 0"></p>
      </div>
    </div>
    <div class="field" id="import-paste-fields" ${paste ? '' : 'hidden'}>
      <label for="import-text">Article text</label>
      <textarea id="import-text" rows="9"
                placeholder="Copy an article from your browser and paste it here, headline and all."></textarea>
      <p class="field-error" id="import-text-error" role="alert" hidden></p>
      <p class="small muted" style="margin:6px 0 0">Keep blank lines between paragraphs so each paragraph weaves cleanly.</p>
    </div>
    <div class="field">
      <label for="import-title">Title <span class="muted" id="import-title-note"></span></label>
      <input type="text" id="import-title" value="${escapeHtml(titleHint)}">
    </div>
    <div class="field" id="import-source-field" ${paste ? '' : 'hidden'}>
      <label for="import-source-url">Original URL (optional)</label>
      <input type="url" id="import-source-url" placeholder="https://…, kept with the lesson for reference">
    </div>`;
}

function applyImportMode(mode) {
  const valid = mode === 'link' || mode === 'file' || mode === 'paste' ? mode : 'link';
  importMode = valid;
  store.set('importMode', valid);
  syncToggleGroup($$('[data-way]'), (b) => b.dataset.way === valid);
  clearFieldError($('#import-url'), $('#import-url-error'));
  clearFieldError($('#import-dropzone'), $('#import-file-error'));
  clearFieldError($('#import-text'), $('#import-text-error'));
  const link = valid === 'link';
  const file = valid === 'file';
  const paste = valid === 'paste';
  const langLabel = targetName();
  $('#import-link-fields').hidden = !link;
  $('#import-file-fields').hidden = !file;
  $('#import-paste-fields').hidden = !paste;
  $('#import-source-field').hidden = !paste;
  const lede = $('#import-lede');
  if (lede) {
    if (link) {
      lede.textContent = `Fetch a web article and weave it into ${langLabel} with vocabulary and grammar notes. Runs in the background so you can keep reading.`;
    } else if (file) {
      lede.textContent = `Drop a local .epub book, .txt, or .md file. Pick a chapter to weave into ${langLabel}, or import a pre-woven .md lesson offline in one click.`;
    } else {
      lede.textContent = `Paste any article text to weave into ${langLabel} without fetching a URL. Works great for paywalled or reader-view articles.`;
    }
  }
  const note = $('#import-title-note');
  if (note) {
    note.textContent = link
      ? '(optional, overrides the fetched headline)'
      : file
        ? '(filled from the file or selected chapter)'
        : '(optional, if the headline is not the first line)';
  }
  const focus = link ? $('#import-url') : (paste ? $('#import-text') : null);
  if (focus && !focus.value) focus.focus();
}

export async function openImport(prefill = '', titleHint = '') {
  openModal('Weave a lesson', '<div id="import-form"><div class="empty"><span class="spinner"></span></div></div>');
  let options;
  try {
    options = await loadImportOptions();
  } catch (err) {
    $('#import-form').innerHTML = `<p class="small" style="color:var(--bad)">${escapeHtml(err.message)}</p>`;
    return;
  }

  if (prefill) importMode = 'link';
  const langLabel = targetName();
  const weaveReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  let extractedDoc = null;
  let selectedChapterText = '';

  const noticeHtml = weaveReady ? '' : `
    <div class="llm-notice-banner" id="import-llm-banner">
      <div>
        <strong>Connect an AI model in Settings to weave links, text, or EPUBs.</strong>
        <span class="small muted">You can still import pre-woven <code>.md</code> lessons offline.</span>
      </div>
      <button type="button" class="btn sm" id="import-open-settings">Open Settings</button>
    </div>`;

  $('#import-form').innerHTML = `
    ${noticeHtml}
    ${importSourceHtml(prefill, titleHint)}
    ${importControlsHtml(options)}
    <div class="row"><button type="button" class="btn primary" id="import-go">Weave into ${escapeHtml(langLabel)}</button>
      <span class="small muted">Best with long-form prose: essays, Wikipedia, features, book chapters.</span></div>
    <div id="import-job"></div>`;

  $('#import-open-settings')?.addEventListener('click', () => openSettings());

  wireImportControls();
  applyImportMode(importMode);
  $$('[data-way]').forEach((button) => button.addEventListener('click',
    () => applyImportMode(button.dataset.way)));

  const dropzone = $('#import-dropzone');
  const fileInput = $('#import-file-input');
  const fileStatus = $('#import-file-status');
  const chapterField = $('#import-chapter-field');
  const chapterSelect = $('#import-chapter');
  const chapterPreview = $('#import-chapter-preview');
  const diglotCallout = $('#import-diglot-callout');

  const selectChapter = (idx) => {
    if (!extractedDoc || !extractedDoc.chapters || !extractedDoc.chapters.length) return;
    const chapter = extractedDoc.chapters[idx] || extractedDoc.chapters[0];
    selectedChapterText = chapter.text || '';
    const titleInput = $('#import-title');
    if (titleInput) {
      titleInput.value = extractedDoc.chapters.length > 1
        ? `${extractedDoc.title}: ${chapter.title}`
        : (chapter.title || extractedDoc.title || '');
    }
    if (chapterPreview) {
      chapterPreview.textContent = chapter.preview
        ? `${chapter.words.toLocaleString()} words — ${chapter.preview}`
        : `${chapter.words.toLocaleString()} words`;
    }
  };

  const handleLocalFile = async (chosen) => {
    if (!chosen) return;
    applyImportMode('file');
    clearFieldError(dropzone, $('#import-file-error'));
    extractedDoc = null;
    selectedChapterText = '';
    if (chapterField) chapterField.hidden = true;
    if (diglotCallout) { diglotCallout.hidden = true; diglotCallout.innerHTML = ''; }
    if (fileStatus) fileStatus.innerHTML = `<span class="spinner"></span> reading ${escapeHtml(chosen.name)}…`;

    try {
      const buffer = await chosen.arrayBuffer();
      const content_base64 = arrayBufferToBase64(buffer);
      const data = await api('/api/import/extract', {
        method: 'POST',
        body: { filename: chosen.name, content_base64 },
      });
      extractedDoc = data;
      const chapters = data.chapters || [];
      if (!chapters.length) throw new Error('No readable text found in that file.');

      const totalWords = chapters.reduce((sum, ch) => sum + Number(ch.words || 0), 0);
      if (fileStatus) {
        fileStatus.textContent = chapters.length > 1
          ? `${chosen.name} (${chapters.length} chapters, ${totalWords.toLocaleString()} words)`
          : `${chosen.name} (${totalWords.toLocaleString()} words)`;
      }

      if (chapters.length > 1 && chapterSelect && chapterField) {
        chapterSelect.innerHTML = chapters.map((ch, i) => `
          <option value="${i}">Chapter ${i + 1}: ${escapeHtml(ch.title)} (${Number(ch.words || 0).toLocaleString()} words)</option>
        `).join('');
        chapterField.hidden = false;
      } else if (chapterField) {
        chapterField.hidden = true;
      }

      selectChapter(0);

      const rawText = chapters[0].text || '';
      const looksDiglot = Boolean(data.is_diglot)
        || (data.kind === 'md' && (rawText.includes('diglot/1') || /^##\s+Read\b/m.test(rawText)));
      if (looksDiglot && diglotCallout) {
        diglotCallout.hidden = false;
        diglotCallout.innerHTML = `
          <div class="diglot-offline-banner">
            <div>
              <strong>Ready-made lesson detected.</strong>
              <span class="small muted">Import directly into your library with no AI model needed.</span>
            </div>
            <button type="button" class="btn primary sm" id="import-diglot-direct">Import offline</button>
          </div>`;
        const directBtn = $('#import-diglot-direct', diglotCallout);
        if (directBtn) {
          directBtn.addEventListener('click', async () => {
            directBtn.disabled = true;
            directBtn.innerHTML = '<span class="spinner"></span> importing';
            try {
              const res = await api('/api/share/import', { method: 'POST', body: { text: rawText } });
              closeModal();
              toast(`Added “${res.title}” to your library`, 'ok');
              window.dispatchEvent(new CustomEvent('diglota:library-changed'));
              location.hash = `#/read/${encodeURIComponent(res.slug)}`;
            } catch (err) {
              directBtn.disabled = false;
              directBtn.textContent = 'Import offline';
              toast(err.message, 'err');
            }
          });
        }
      }
    } catch (err) {
      if (fileStatus) {
        fileStatus.innerHTML = `<span style="color:var(--bad)">${escapeHtml(err.message)}</span>`;
      }
      toast(err.message, 'err');
    }
  };

  if (chapterSelect) {
    chapterSelect.addEventListener('change', () => selectChapter(Number(chapterSelect.value) || 0));
  }
  if (dropzone && fileInput) {
    dropzone.addEventListener('click', () => fileInput.click());
    dropzone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        fileInput.click();
      }
    });
    fileInput.addEventListener('change', () => {
      const chosen = fileInput.files && fileInput.files[0];
      if (chosen) handleLocalFile(chosen);
    });
    const formHost = $('#import-form');
    const toggleDrag = (over) => dropzone.classList.toggle('is-dragover', over);
    for (const target of [dropzone, formHost].filter(Boolean)) {
      target.addEventListener('dragover', (event) => {
        event.preventDefault();
        toggleDrag(true);
      });
      target.addEventListener('dragleave', (event) => {
        if (!target.contains(event.relatedTarget)) toggleDrag(false);
      });
      target.addEventListener('drop', (event) => {
        event.preventDefault();
        toggleDrag(false);
        const dropped = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
        if (dropped) handleLocalFile(dropped);
      });
    }
  }

  $('#import-go').addEventListener('click', async () => {
    const link = importMode === 'link';
    const file = importMode === 'file';
    const urlInput = $('#import-url');
    const textInput = $('#import-text');
    const url = link ? urlInput.value.trim() : '';
    const text = link ? '' : (file ? selectedChapterText.trim() : textInput.value.trim());
    if (link && !url) {
      setFieldError(urlInput, $('#import-url-error'), 'Paste a URL first, or switch to a file or pasted text.');
      return;
    }
    if (file && !text) {
      setFieldError(dropzone, $('#import-file-error'), 'Drop or choose an .epub, .txt, or .md file first.');
      return;
    }
    if (!link && !file && !text) {
      setFieldError(textInput, $('#import-text-error'), 'Paste the article text first.');
      return;
    }
    const button = $('#import-go');
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span> queueing';
    try {
      const response = await api('/api/import', {
        method: 'POST',
        body: {
          url: url || null,
          text: text || null,
          source_url: importMode === 'paste' ? ($('#import-source-url').value.trim() || null) : null,
          title_hint: $('#import-title').value.trim() || null,
          level: importChoice.level,
          ratio: importChoice.ratio,
          weave: importChoice.weave,
        },
      });
      $('#import-job').innerHTML = `<div data-job-detail="${escapeHtml(response.job_id)}" style="margin-top:16px"></div>`;
      const job = await api(`/api/jobs/${encodeURIComponent(response.job_id)}`);
      updateJob(job);
      button.textContent = 'Weaving in background';
      button.classList.remove('primary');
      button.disabled = true;
    } catch (err) {
      toast(err.message, 'err');
      button.disabled = false;
      button.textContent = `Weave into ${langLabel}`;
    }
  });
}

const PROVIDER_PRESETS = [
  { id: 'openai', label: 'OpenAI', base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini', local: false },
  { id: 'deepseek', label: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', local: false },
  { id: 'openrouter', label: 'OpenRouter', base_url: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini', local: false },
  { id: 'ollama', label: 'Ollama', base_url: 'http://localhost:11434/v1', model: 'qwen2.5:7b', local: true },
  { id: 'lmstudio', label: 'LM Studio', base_url: 'http://localhost:1234/v1', model: 'local-model', local: true },
];

const LOCAL_LOOKUP_PRESETS = [
  { id: 'ollama', label: 'Ollama (local)', base_url: 'http://localhost:11434/v1', model: 'qwen2.5:7b', local: true },
  { id: 'lmstudio', label: 'LM Studio (local)', base_url: 'http://localhost:1234/v1', model: 'local-model', local: true },
];

const TTS_PRESETS = [
  { id: 'browser', label: 'Browser Web Speech', base_url: '', model: '', local: true },
  { id: 'kokoro', label: 'Kokoro-FastAPI', base_url: 'http://localhost:8880/v1', model: 'kokoro', local: true },
  { id: 'openedai', label: 'OpenedAI Speech', base_url: 'http://localhost:8000/v1', model: 'tts-1', local: true },
  { id: 'openai', label: 'OpenAI TTS', base_url: 'https://api.openai.com/v1', model: 'tts-1', local: false },
];

const TTS_SAMPLES = {
  es: 'Hola, esta es una prueba de voz para tu lectura bilingüe.',
  en: 'Hello, this is a voice sample for your bilingual reading session.',
  fr: 'Bonjour, ceci est un exemple de voix pour votre lecture bilingue.',
  de: 'Hallo, dies ist eine Stimmprobe für dein zweisprachiges Lesen.',
  ja: 'こんにちは、これはバイリンガル読書の音声テストです。',
  ko: '안녕하세요, 이중 언어 읽기 음성 테스트입니다.',
  zh: '你好，这是双语阅读的语音测试。',
};

function formatBytes(bytes) {
  const num = Number(bytes) || 0;
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

export async function openSettings() {
  let current;
  let ttsVoicesPayload = null;
  try {
    [current, ttsVoicesPayload] = await Promise.all([
      api('/api/settings'),
      api('/api/tts/voices').catch(() => null),
    ]);
  } catch (err) {
    toast(err.message, 'err');
    return;
  }
  const llm = current.llm || {};
  const lookup = current.lookup_llm || {};
  const tts = current.tts || { provider: 'browser', ready: true, voices: {} };
  const activePair = getLanguagePair();
  const ttsProvider = tts.provider || 'browser';
  const ttsIsBrowser = ttsProvider === 'browser';
  const cacheStats = ttsVoicesPayload?.cache || { files: 0, bytes: 0, max_bytes: 250 * 1024 * 1024 };
  const remoteVoices = Array.isArray(ttsVoicesPayload?.voices) ? ttsVoicesPayload.voices : [];

  const ttsStatus = ttsIsBrowser
    ? '<span class="chip ok">Browser Web Speech</span>'
    : (tts.ready
      ? `<span class="chip ok">Ready</span> <span class="small muted">${escapeHtml(tts.model || ttsProvider)}</span>`
      : '<span class="chip warn">Incomplete</span>');

  const ttsKeyNote = tts.key_set
    ? `Key saved (${escapeHtml(tts.key_hint || 'set')}). Leave blank to keep it.`
    : (tts.local ? 'Optional for local servers.' : 'Required for cloud providers; optional for localhost.');

  const defaultStatus = llm.ready
    ? `<span class="chip ok">Ready</span> <span class="small muted">${escapeHtml(llm.model || '')}</span>`
    : '<span class="chip warn">Not configured</span> <span class="small muted">Reading and review still work offline.</span>';

  const lookupStatus = lookup.override
    ? (lookup.ready
      ? `<span class="chip ok">Custom: ${escapeHtml(lookup.effective_model || lookup.model || 'ready')}</span>`
      : '<span class="chip warn">Incomplete</span>')
    : '<span class="chip">Using default model</span>';

  const lookupKeyNote = lookup.key_set
    ? `Key saved (${escapeHtml(lookup.key_hint || 'set')}).`
    : (lookup.local ? 'Optional for local servers.' : 'Optional for localhost or same endpoint.');

  openModal('Settings', `
    <section class="settings-section">
      <div class="settings-section-head">
        <h3>Default AI model</h3>
        <div class="settings-state">${defaultStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Used for weaving new lessons, grammar explanations, and sentence translations.</p>
      <fieldset class="field">
        <legend>Quick presets</legend>
        <div class="chips provider-presets" id="settings-presets" role="group" aria-label="Quick presets">
          ${PROVIDER_PRESETS.map((p) => `
            <button type="button" class="choice sm" data-preset="${escapeHtml(p.id)}" aria-pressed="false"
                    title="${escapeHtml(p.base_url)}">${escapeHtml(p.label)}</button>`).join('')}
        </div>
      </fieldset>
      <div class="field">
        <label for="set-base-url">API base URL</label>
        <input type="text" id="set-base-url" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="https://api.openai.com/v1" value="${escapeHtml(llm.base_url || '')}">
      </div>
      <div class="field">
        <label for="set-model">Model</label>
        <input type="text" id="set-model" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="e.g. gpt-4o-mini or qwen2.5:7b" value="${escapeHtml(llm.model || '')}">
      </div>
      <div class="field">
        <label for="set-key">API key
          <span class="muted">${llm.key_set
            ? `Key saved (${escapeHtml(llm.key_hint || 'set')}). Leave blank to keep it.`
            : (llm.local ? 'Optional for local servers.' : 'Required for cloud providers; optional for localhost.')}</span></label>
        <input type="password" id="set-key" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="${llm.key_set ? 'leave blank to keep current key' : 'paste your API key (optional for localhost)'}">
        <p class="small muted" style="margin:6px 0 0">Stored locally on this machine and sent only to your chosen endpoint.</p>
      </div>
      <div id="settings-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px">
        <button type="button" class="btn sm" id="settings-test">Test connection</button>
        <button type="button" class="btn ghost sm" id="settings-clear">Clear key</button>
      </div>
    </section>

    <section class="settings-section settings-lookup-card">
      <div class="settings-section-head">
        <h3>Local / Fast Word Lookup model <span class="muted small">(optional)</span></h3>
        <div class="settings-state">${lookupStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Route quick word lookups to a fast local model (like Ollama or LM Studio) while keeping your default model for weaving full lessons.</p>
      <fieldset class="field">
        <legend>Local server presets</legend>
        <div class="chips provider-presets" id="settings-lookup-presets" role="group" aria-label="Local server presets">
          ${LOCAL_LOOKUP_PRESETS.map((p) => `
            <button type="button" class="choice sm" data-lookup-preset="${escapeHtml(p.id)}" aria-pressed="false"
                    title="${escapeHtml(p.base_url)}">${escapeHtml(p.label)}</button>`).join('')}
        </div>
      </fieldset>
      <div class="field">
        <label for="set-lookup-base-url">API base URL <span class="muted">(leave blank to use default)</span></label>
        <input type="text" id="set-lookup-base-url" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="http://localhost:11434/v1" value="${escapeHtml(lookup.base_url || '')}">
      </div>
      <div class="field">
        <label for="set-lookup-model">Model <span class="muted">(leave blank to use default)</span></label>
        <input type="text" id="set-lookup-model" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="e.g. qwen2.5:7b or gemma3:4b" value="${escapeHtml(lookup.model || '')}">
      </div>
      <div class="field">
        <label for="set-lookup-key">API key <span class="muted">${lookupKeyNote}</span></label>
        <input type="password" id="set-lookup-key" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="${lookup.key_set ? 'leave blank to keep current key' : 'optional for localhost'}">
      </div>
      <div id="settings-lookup-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px">
        <button type="button" class="btn sm" id="settings-lookup-test">Test lookup connection</button>
        <button type="button" class="btn ghost sm" id="set-lookup-clear">Use default model</button>
      </div>
    </section>

    <section class="settings-section settings-tts-card">
      <div class="settings-section-head">
        <h3>Voice &amp; Audio (TTS)</h3>
        <div class="settings-state" id="settings-tts-state">${ttsStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Use built-in browser voices offline or connect any OpenAI-compatible <code>/v1/audio/speech</code> server (Kokoro-FastAPI, OpenedAI Speech, Piper HTTP, or OpenAI TTS) with local audio caching.</p>
      <fieldset class="field">
        <legend>TTS engine preset</legend>
        <div class="chips provider-presets" id="settings-tts-presets" role="group" aria-label="TTS engine presets">
          ${TTS_PRESETS.map((p) => {
            const active = p.id === ttsProvider;
            return `<button type="button" class="choice sm${active ? ' active' : ''}" data-tts-preset="${escapeHtml(p.id)}" aria-pressed="${active ? 'true' : 'false'}"
                    title="${escapeHtml(p.base_url || 'Built-in browser speechSynthesis')}">${escapeHtml(p.label)}</button>`;
          }).join('')}
        </div>
      </fieldset>
      <div id="settings-tts-endpoint-fields" ${ttsIsBrowser ? 'hidden' : ''}>
        <div class="field">
          <label for="set-tts-base-url">TTS API base URL</label>
          <input type="text" id="set-tts-base-url" autocapitalize="off" autocorrect="off" spellcheck="false"
                 placeholder="http://localhost:8880/v1" value="${escapeHtml(tts.base_url || '')}">
        </div>
        <div class="field">
          <label for="set-tts-model">TTS model</label>
          <input type="text" id="set-tts-model" autocapitalize="off" autocorrect="off" spellcheck="false"
                 placeholder="e.g. kokoro or tts-1" value="${escapeHtml(tts.model || '')}">
        </div>
        <div class="field">
          <label for="set-tts-key">TTS API key <span class="muted">${ttsKeyNote}</span></label>
          <input type="password" id="set-tts-key" autocapitalize="off" autocorrect="off" spellcheck="false"
                 placeholder="${tts.key_set ? 'leave blank to keep current key' : 'optional for localhost'}">
        </div>
      </div>
      <div class="settings-voice-grid">
        <div class="field">
          <label for="set-tts-target-voice">${escapeHtml(targetName())} voice</label>
          <select id="set-tts-target-voice" aria-label="${escapeHtml(targetName())} voice"></select>
        </div>
        <div class="field">
          <label for="set-tts-base-voice">${escapeHtml(baseName())} voice</label>
          <select id="set-tts-base-voice" aria-label="${escapeHtml(baseName())} voice"></select>
        </div>
      </div>
      <div id="settings-tts-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-test">Test voice</button>
        <button type="button" class="btn ghost sm" id="settings-tts-cache-clear">Clear audio cache</button>
        <span class="small muted" id="settings-tts-cache-info">${cacheStats.files} clips (${formatBytes(cacheStats.bytes)})</span>
      </div>
    </section>

    <section class="settings-section settings-shortcuts-card">
      <div class="settings-section-head">
        <h3>Keyboard shortcuts</h3>
      </div>
      <p class="small muted" style="margin:4px 0 10px">Disable single-key shortcuts if you use voice dictation or prefer not to trigger actions from unmodified letter keys. Quick switcher (Ctrl/Cmd+K) and Esc stay active.</p>
      <label class="toggle" for="set-shortcuts-enabled">
        <input type="checkbox" id="set-shortcuts-enabled" ${prefs.shortcutsEnabled !== false ? 'checked' : ''}>
        <span>Enable single-key shortcuts</span>
      </label>
    </section>

    <div class="row settings-footer">
      <button type="button" class="btn primary" id="settings-save">Save settings</button>
      <span class="spacer"></span>
      <button type="button" class="btn ghost sm" id="settings-quit"
              title="Stop the local app server. Everything is already saved on disk.">Quit the app</button>
    </div>`);

  const summarizeSaved = (fresh) => {
    const parts = [];
    if (fresh.llm?.ready) parts.push(`default: ${fresh.llm.model}`);
    if (fresh.lookup_llm?.override) {
      parts.push(fresh.lookup_llm.ready
        ? `lookup: ${fresh.lookup_llm.effective_model}`
        : 'lookup: incomplete');
    }
    if (parts.length) return `Saved (${parts.join(', ')}).`;
    return 'Settings saved.';
  };

  const send = async (body, button, { reopen = false } = {}) => {
    const label = button.textContent;
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span> saving';
    try {
      const fresh = await api('/api/settings', { method: 'POST', body });
      if (fresh.tts) {
        syncTtsConfig(fresh.tts);
        if (fresh.tts.provider && fresh.tts.provider !== 'browser' && fresh.tts.ready) {
          api('/api/tts/voices').then((v) => { if (v) syncTtsConfig(v); }).catch(() => {});
        }
      }
      refreshVoices();
      await refreshDuePill();
      syncLanguageLabels();
      toast(summarizeSaved(fresh), 'ok');
      if (reopen) openSettings();
      else closeModal();
    } catch (err) {
      button.disabled = false;
      button.textContent = label;
      toast(err.message, 'err');
    }
  };

  const shortcutsToggle = $('#set-shortcuts-enabled');
  if (shortcutsToggle) {
    shortcutsToggle.addEventListener('change', () => {
      savePref('shortcutsEnabled', shortcutsToggle.checked);
      toast(shortcutsToggle.checked ? 'Single-key shortcuts enabled' : 'Single-key shortcuts disabled');
    });
  }

  let selectedTtsProvider = ttsProvider;

  const populateVoiceSelects = async (provider) => {
    const targetSel = $('#set-tts-target-voice');
    const baseSel = $('#set-tts-base-voice');
    if (!targetSel || !baseSel) return;

    const savedTarget = (tts.voices?.[activePair.id]?.target) || getVoiceOverride('target', activePair.id) || '';
    const savedBase = (tts.voices?.[activePair.id]?.base) || getVoiceOverride('base', activePair.id) || '';

    const fillSelect = (sel, opts, currentVal) => {
      sel.innerHTML = opts
        .map((o) => `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</option>`)
        .join('');
      if (currentVal && !opts.some((o) => o.value === currentVal)) {
        sel.insertAdjacentHTML('beforeend', `<option value="${escapeHtml(currentVal)}">${escapeHtml(currentVal)}</option>`);
      }
      sel.value = currentVal || '';
    };

    if (provider === 'browser') {
      const voices = await ensureVoicesLoaded(300);
      const targetRanked = listVoicesFor(voices, 'target');
      const baseRanked = listVoicesFor(voices, 'base');
      fillSelect(targetSel, [
        { value: '', label: 'Auto (highest-ranked browser voice)' },
        ...targetRanked.map((v) => ({
          value: v.voiceURI || v.name,
          label: `${v.name}${v.lang ? ` (${v.lang})` : ''}`,
        })),
      ], savedTarget);
      fillSelect(baseSel, [
        { value: '', label: 'Auto (highest-ranked browser voice)' },
        ...baseRanked.map((v) => ({
          value: v.voiceURI || v.name,
          label: `${v.name}${v.lang ? ` (${v.lang})` : ''}`,
        })),
      ], savedBase);
    } else {
      const serverList = remoteVoices.length ? remoteVoices : [
        { id: 'alloy', name: 'Alloy' },
        { id: 'ash', name: 'Ash' },
        { id: 'coral', name: 'Coral' },
        { id: 'echo', name: 'Echo' },
        { id: 'fable', name: 'Fable' },
        { id: 'nova', name: 'Nova' },
        { id: 'onyx', name: 'Onyx' },
        { id: 'sage', name: 'Sage' },
        { id: 'shimmer', name: 'Shimmer' },
      ];
      const opts = [
        { value: '', label: 'Auto (server default)' },
        ...serverList.map((v) => ({
          value: v.id || v.name,
          label: v.lang ? `${v.name || v.id} (${v.lang})` : (v.name || v.id),
        })),
      ];
      fillSelect(targetSel, opts, savedTarget);
      fillSelect(baseSel, opts, savedBase);
    }
  };

  populateVoiceSelects(selectedTtsProvider);

  const ttsPresetModels = new Set(TTS_PRESETS.map((p) => p.model).filter(Boolean));
  $$('#settings-tts-presets [data-tts-preset]').forEach((button) => {
    button.addEventListener('click', () => {
      const preset = TTS_PRESETS.find((p) => p.id === button.dataset.ttsPreset);
      if (!preset) return;
      selectedTtsProvider = preset.id;
      syncToggleGroup($$('#settings-tts-presets [data-tts-preset]'), button);
      const fields = $('#settings-tts-endpoint-fields');
      if (fields) fields.hidden = preset.id === 'browser';
      const urlInput = $('#set-tts-base-url');
      const modelInput = $('#set-tts-model');
      const keyInput = $('#set-tts-key');
      if (preset.id !== 'browser') {
        if (urlInput) urlInput.value = preset.base_url;
        if (modelInput) {
          modelInput.placeholder = `e.g. ${preset.model}`;
          if (!modelInput.value.trim() || ttsPresetModels.has(modelInput.value.trim())) {
            modelInput.value = preset.model;
          }
        }
        if (keyInput) {
          keyInput.placeholder = preset.local ? 'optional for localhost' : 'paste your API key';
        }
      }
      const testRes = $('#settings-tts-test-result');
      if (testRes) { testRes.hidden = true; testRes.textContent = ''; }
      populateVoiceSelects(selectedTtsProvider);
    });
  });

  const ttsTestBtn = $('#settings-tts-test');
  const ttsTestResult = $('#settings-tts-test-result');
  if (ttsTestBtn && ttsTestResult) {
    ttsTestBtn.addEventListener('click', async () => {
      const chosenVoice = $('#set-tts-target-voice')?.value || '';
      const langCode = targetCode();
      const sampleText = TTS_SAMPLES[langCode] || TTS_SAMPLES.en;

      if (selectedTtsProvider === 'browser') {
        setVoiceOverride('target', chosenVoice, activePair.id);
        refreshVoices();
        speak(sampleText, 'target');
        ttsTestResult.hidden = false;
        ttsTestResult.className = 'settings-test-result ok';
        ttsTestResult.textContent = `✓ Playing browser voice sample (${targetName()})`;
        return;
      }

      ttsTestBtn.disabled = true;
      ttsTestBtn.innerHTML = '<span class="spinner"></span> testing…';
      ttsTestResult.hidden = false;
      ttsTestResult.className = 'settings-test-result';
      ttsTestResult.textContent = 'Synthesizing sample…';
      try {
        const payload = {
          provider: selectedTtsProvider,
          base_url: $('#set-tts-base-url')?.value.trim() || null,
          model: $('#set-tts-model')?.value.trim() || null,
          voice: chosenVoice || null,
          lang: langCode,
          text: sampleText,
        };
        const typedKey = $('#set-tts-key')?.value.trim();
        if (typedKey) payload.api_key = typedKey;

        const res = await fetch('/api/tts/test', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Diglota-Request': '1',
          },
          body: JSON.stringify(payload),
        });
        if (!res.ok) {
          let detail = `HTTP ${res.status}`;
          try {
            const data = await res.json();
            if (data?.detail) detail = data.detail;
          } catch {}
          throw new Error(detail);
        }
        const latency = res.headers.get('X-TTS-Latency-Ms');
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.onended = () => { try { URL.revokeObjectURL(url); } catch {} };
        audio.onerror = () => { try { URL.revokeObjectURL(url); } catch {} };
        await audio.play().catch(() => {});
        ttsTestResult.className = 'settings-test-result ok';
        ttsTestResult.textContent = `✓ Sample synthesized${latency ? ` in ${latency} ms` : ''}`;
      } catch (err) {
        ttsTestResult.className = 'settings-test-result err';
        ttsTestResult.textContent = `✗ ${err.message}`;
      } finally {
        ttsTestBtn.disabled = false;
        ttsTestBtn.textContent = 'Test voice';
      }
    });
  }

  const clearCacheBtn = $('#settings-tts-cache-clear');
  if (clearCacheBtn) {
    clearCacheBtn.addEventListener('click', async () => {
      clearCacheBtn.disabled = true;
      try {
        const res = await api('/api/tts/cache/clear', { method: 'POST' });
        const info = $('#settings-tts-cache-info');
        if (info) info.textContent = '0 clips (0 B)';
        toast(`Cleared ${res.cleared_files || 0} cached audio clips.`);
      } catch (err) {
        toast(err.message, 'err');
      } finally {
        clearCacheBtn.disabled = false;
      }
    });
  }

  $('#settings-save').addEventListener('click', () => {
    const body = {
      llm_base_url: $('#set-base-url').value.trim(),
      llm_model: $('#set-model').value.trim(),
      lookup_llm_base_url: $('#set-lookup-base-url').value.trim(),
      lookup_llm_model: $('#set-lookup-model').value.trim(),
      tts_provider: selectedTtsProvider,
      tts_base_url: $('#set-tts-base-url')?.value.trim() || '',
      tts_model: $('#set-tts-model')?.value.trim() || '',
    };
    const defaultKey = $('#set-key').value.trim();
    if (defaultKey) body.llm_api_key = defaultKey;

    const lookupKey = $('#set-lookup-key').value.trim();
    if (lookupKey) body.lookup_llm_api_key = lookupKey;
    else if (!body.lookup_llm_base_url && !body.lookup_llm_model) body.lookup_llm_api_key = '';

    const ttsKey = $('#set-tts-key')?.value.trim();
    if (ttsKey) body.tts_api_key = ttsKey;
    else if (selectedTtsProvider === 'browser' && !body.tts_base_url) body.tts_api_key = '';

    const nextTargetVoice = $('#set-tts-target-voice')?.value || '';
    const nextBaseVoice = $('#set-tts-base-voice')?.value || '';
    setVoiceOverride('target', nextTargetVoice, activePair.id);
    setVoiceOverride('base', nextBaseVoice, activePair.id);
    body.tts_voices = getVoiceOverrides();

    send(body, $('#settings-save'));
  });

  const wireProbe = ({ btnId, resultId, role, urlId, modelId, keyId, label }) => {
    const btn = $(btnId);
    const resultEl = $(resultId);
    if (!btn || !resultEl) return;
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner"></span> testing…';
      resultEl.hidden = false;
      resultEl.className = 'settings-test-result';
      resultEl.textContent = 'Testing endpoint…';
      const payload = {
        role,
        base_url: $(urlId).value.trim() || null,
        model: $(modelId).value.trim() || null,
      };
      const typedKey = $(keyId).value.trim();
      if (typedKey) payload.api_key = typedKey;
      try {
        const res = await api('/api/settings/test', { method: 'POST', body: payload });
        resultEl.className = `settings-test-result ${res.ok ? 'ok' : 'err'}`;
        if (res.ok) {
          resultEl.textContent = `✓ Connected in ${res.latency_ms} ms${res.model ? ` (${res.model})` : ''}`;
        } else {
          resultEl.textContent = `✗ ${res.detail || 'Connection failed'}`;
        }
      } catch (err) {
        resultEl.className = 'settings-test-result err';
        resultEl.textContent = `✗ ${err.message}`;
      } finally {
        btn.disabled = false;
        btn.textContent = label;
      }
    });
  };

  const presetModels = new Set(PROVIDER_PRESETS.map((p) => p.model));
  $$('#settings-presets [data-preset]').forEach((button) => {
    button.addEventListener('click', () => {
      const preset = PROVIDER_PRESETS.find((p) => p.id === button.dataset.preset);
      if (!preset) return;
      syncToggleGroup($$('#settings-presets [data-preset]'), button);
      const urlInput = $('#set-base-url');
      const modelInput = $('#set-model');
      const keyInput = $('#set-key');
      if (urlInput) urlInput.value = preset.base_url;
      if (modelInput) {
        modelInput.placeholder = `e.g. ${preset.model}`;
        if (!modelInput.value.trim() || presetModels.has(modelInput.value.trim())) {
          modelInput.value = preset.model;
        }
      }
      if (keyInput) {
        keyInput.placeholder = preset.local ? 'optional for local servers' : 'paste your API key';
      }
      const res = $('#settings-test-result');
      if (res) { res.hidden = true; res.textContent = ''; }
    });
  });

  const lookupPresetModels = new Set(LOCAL_LOOKUP_PRESETS.map((p) => p.model));
  $$('#settings-lookup-presets [data-lookup-preset]').forEach((button) => {
    button.addEventListener('click', () => {
      const preset = LOCAL_LOOKUP_PRESETS.find((p) => p.id === button.dataset.lookupPreset);
      if (!preset) return;
      syncToggleGroup($$('#settings-lookup-presets [data-lookup-preset]'), button);
      const urlInput = $('#set-lookup-base-url');
      const modelInput = $('#set-lookup-model');
      if (urlInput) urlInput.value = preset.base_url;
      if (modelInput) {
        modelInput.placeholder = `e.g. ${preset.model}`;
        if (!modelInput.value.trim() || lookupPresetModels.has(modelInput.value.trim())) {
          modelInput.value = preset.model;
        }
      }
      const res = $('#settings-lookup-test-result');
      if (res) { res.hidden = true; res.textContent = ''; }
    });
  });

  wireProbe({
    btnId: '#settings-test',
    resultId: '#settings-test-result',
    role: 'default',
    urlId: '#set-base-url',
    modelId: '#set-model',
    keyId: '#set-key',
    label: 'Test connection',
  });
  wireProbe({
    btnId: '#settings-lookup-test',
    resultId: '#settings-lookup-test-result',
    role: 'lookup',
    urlId: '#set-lookup-base-url',
    modelId: '#set-lookup-model',
    keyId: '#set-lookup-key',
    label: 'Test lookup connection',
  });

  $('#settings-clear').addEventListener('click', () =>
    send({ llm_api_key: '', llm_base_url: '', llm_model: '' }, $('#settings-clear'), { reopen: true }));
  $('#set-lookup-clear').addEventListener('click', () =>
    send({ lookup_llm_api_key: '', lookup_llm_base_url: '', lookup_llm_model: '' }, $('#set-lookup-clear'), { reopen: true }));

  $('#settings-quit').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    if (button.dataset.armed !== '1') {
      button.dataset.armed = '1';
      button.classList.add('danger');
      button.textContent = 'Quit the app?';
      setTimeout(() => {
        if (button.dataset.armed === '1') {
          button.dataset.armed = '0';
          button.classList.remove('danger');
          button.textContent = 'Quit the app';
        }
      }, 3500);
      return;
    }
    button.disabled = true;
    try {
      await api('/api/quit', { method: 'POST' });
      closeModal();
      toast('Stopped. Everything is saved. You can close this tab.');
    } catch (err) {
      button.disabled = false;
      button.dataset.armed = '0';
      button.classList.remove('danger');
      button.textContent = 'Quit the app';
      toast(err.message, 'err');
    }
  });
}

export function downloadShare(slug) {
  const url = `/api/transfer/export/${encodeURIComponent(slug)}`;
  const link = document.createElement('a');
  link.href = url;
  link.download = '';
  document.body.appendChild(link);
  link.click();
  link.remove();
  toast('Exported lesson as .md');
}

export function openSharedLesson() {
  openModal('Open a shared lesson', `
    <p class="small muted" style="margin-top:0">Open a bilingual lesson file (<code>.md</code>) someone sent you, or paste its text below. You can preview what it teaches before adding it to your library.</p>
    <div class="field">
      <label for="share-file">Choose a lesson file</label>
      <input type="file" id="share-file" accept=".md,.markdown,text/markdown,text/plain">
    </div>
    <div class="field">
      <label for="share-paste">…or paste the lesson text</label>
      <textarea id="share-paste" rows="5" placeholder="Paste the shared lesson Markdown here…"></textarea>
      <p class="field-error" id="share-paste-error" role="alert" hidden></p>
    </div>
    <div class="row"><button type="button" class="btn primary" id="share-look">Preview lesson</button>
      <span class="small muted">Works completely offline.</span></div>
    <div id="share-report"></div>`);

  $('#share-file').addEventListener('change', (event) => {
    const chosen = event.target.files && event.target.files[0];
    if (!chosen) return;
    const reader = new FileReader();
    reader.onload = () => {
      const pasteInput = $('#share-paste');
      if (pasteInput) pasteInput.value = String(reader.result || '');
      clearFieldError(pasteInput, $('#share-paste-error'));
    };
    reader.onerror = () => toast('Could not read that file', 'err');
    reader.readAsText(chosen);
  });
  $('#share-look').addEventListener('click', lookAtShared);
}

async function lookAtShared() {
  const pasteInput = $('#share-paste');
  const text = pasteInput ? pasteInput.value : '';
  const host = $('#share-report');
  if (!text.trim()) {
    setFieldError(pasteInput, $('#share-paste-error'), 'Choose a file or paste a lesson first.');
    return;
  }
  clearFieldError(pasteInput, $('#share-paste-error'));
  host.innerHTML = '<div class="empty"><span class="spinner"></span></div>';
  try {
    const report = await api('/api/transfer/inspect', { method: 'POST', body: { text } });
    host.innerHTML = shareReport(report);
    const accept = $('#share-accept');
    if (accept) accept.addEventListener('click', () => acceptShared(text));
  } catch (err) {
    host.innerHTML = `<div class="empty"><h3>Could not read that file</h3><p>${escapeHtml(err.message)}</p></div>`;
  }
}

function shareReport(report) {
  if (!report.ok) {
    return `<div class="panel"><h3>Not a ready-made lesson</h3>
      <p class="panel-sub">${escapeHtml(report.error || 'This file could not be read as a lesson.')}</p>
      <p class="small muted">Use <strong>+ Weave</strong> to turn a plain article, text file, or EPUB into a new bilingual lesson.</p></div>`;
  }

  const stats = report.stats || {};
  const share = report.share || {};
  const known = report.known || {};
  const percent = Math.round((stats.target_ratio ?? stats.spanish_ratio ?? 0) * 100);
  const langLabel = targetName();
  const safeReportUrl = safeHttpUrl(report.url);

  const provenance = [];
  if (share.creator) provenance.push(`shared by <strong>${escapeHtml(share.creator)}</strong>`);
  if (share.created) provenance.push(`on ${escapeHtml(share.created)}`);
  if (share.origin) provenance.push(escapeHtml(share.origin));
  const provenanceLine = provenance.length
    ? `${provenance.join(' ')}.`
    : 'Ready to add to your library.';

  const warnings = [];
  if (report.intact === false) {
    warnings.push('<div class="share-warning">This lesson was edited after export. You can still read and import it normally.</div>');
  }
  if (report.duplicate) {
    warnings.push(`<div class="panel duplicate">
      <h3>Already in your library</h3>
      <p class="panel-sub">Matches <a href="#/read/${encodeURIComponent(report.duplicate.slug)}">${escapeHtml(report.duplicate.title)}</a>.
      Importing will add a second copy.</p></div>`);
  }

  const taught = known && known.total
    ? `<p class="panel-sub">Of the <strong>${known.total}</strong> focus phrases here,
        <strong>${known.known || 0}</strong> are already in your deck
        (${Math.round((known.ratio || 0) * 100)}%).</p>`
    : '';

  return `<div class="panel share-panel">
    <h3>${escapeHtml(report.title || 'Untitled')}</h3>
    <p class="panel-sub">${provenanceLine}</p>
    <div class="share-facts">
      <span>${stats.words || 0} words</span>
      <span>${percent}% ${escapeHtml(langLabel)}</span>
      <span>${stats.paragraphs || 0} paragraphs</span>
      ${report.level ? `<span>level ${escapeHtml(report.level)}</span>` : ''}
      ${report.anchor_count ? `<span>${report.anchor_count} vocabulary notes</span>` : ''}
      ${report.grammar_count ? `<span>${report.grammar_count} grammar notes</span>` : ''}
    </div>
    ${report.author ? `<p class="small muted">By ${escapeHtml(report.author)}${safeReportUrl ? `, <a href="${escapeHtml(safeReportUrl)}" target="_blank" rel="noopener">original</a>` : ''}</p>` : ''}
    ${report.preview ? `<p class="share-preview">${escapeHtml(report.preview)}</p>` : ''}
    ${(report.teaches || []).length ? `<div class="share-teaches"><div class="small muted">Focus vocabulary</div>
      <div class="row">${report.teaches.slice(0, 14).map((t) => `<span class="chip"><span ${targetLangAttr()}>${escapeHtml(t.es)}</span>${t.en ? ` <span class="muted">${escapeHtml(t.en)}</span>` : ''}</span>`).join('')}</div></div>` : ''}
    ${taught}
    ${warnings.join('')}
    <div class="row share-actions">
      <button type="button" class="btn primary" id="share-accept">Add to library</button>
    </div>
  </div>`;
}

async function acceptShared(text) {
  const button = $('#share-accept');
  button.disabled = true;
  try {
    const result = await api('/api/transfer/import', { method: 'POST', body: { text } });
    closeModal();
    window.dispatchEvent(new CustomEvent('diglota:library-changed'));
    toast(`Added “${result.title}” to your library`, 'ok');
    location.hash = `#/read/${encodeURIComponent(result.slug)}`;
  } catch (err) {
    button.disabled = false;
    toast(err.message, 'err');
  }
}
