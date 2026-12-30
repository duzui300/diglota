import { $, $$ } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { emitWordSaved } from '../lib/events.js';
import { refreshDuePill } from '../lib/state.js';
import { getPopoverAnchor } from './popover-shell.js';

export const pendingSaveTerms = new Set();

export function pendingKey(raw, pair = null) {
  const key = raw ? String(raw).toLowerCase() : '';
  if (!key) return '';
  return pair?.id ? `${pair.id}:${key}` : key;
}

export function addSavedKeys(savedTerm, candidates) {
  const added = [];
  if (!savedTerm || typeof savedTerm.add !== 'function') return added;
  for (const raw of candidates) {
    const key = raw ? String(raw).toLowerCase() : '';
    if (key && !savedTerm.has(key)) {
      savedTerm.add(key);
      added.push(key);
    }
  }
  return added;
}

export function addPendingSaveKeys(candidates, pair = null) {
  const added = [];
  for (const raw of candidates) {
    const key = pendingKey(raw, pair);
    if (key && !pendingSaveTerms.has(key)) {
      pendingSaveTerms.add(key);
      added.push(key);
    }
  }
  return added;
}

export function isSavePending(data, word, pair = null) {
  if (!pendingSaveTerms.size) return false;
  const candidates = [data.lemma, data.display || data.term || word, word];
  return candidates.some((raw) => {
    const key = pendingKey(raw, pair);
    return Boolean(key && pendingSaveTerms.has(key));
  });
}

export function isAlreadySaved(savedTerm, data, word) {
  if (!savedTerm) return false;
  const lemmaKey = String(data.lemma || '').toLowerCase();
  const displayKey = String(data.display || data.term || word || '').toLowerCase();
  const wordKey = word ? String(word).toLowerCase() : '';
  return Boolean((lemmaKey && savedTerm.has(lemmaKey))
    || (displayKey && savedTerm.has(displayKey))
    || (wordKey && savedTerm.has(wordKey)));
}

export function notifyWordSaved(payload, onSaved) {
  if (onSaved) {
    onSaved(payload);
  } else {
    $$('.w').forEach((el) => {
      if (el.dataset.word?.toLowerCase() === String(payload.term).toLowerCase()) el.classList.add('saved');
    });
  }
  emitWordSaved(payload);
}

export function buildSavePayload(data, { termToSave, lemmaToSave, slug, sentence, contextRuns = null }) {
  return {
    term: termToSave, lemma: lemmaToSave, gloss: data.gloss || null, pos: data.pos || null,
    note: [data.sense, data.note].filter(Boolean).join('. ') || null,
    reading: data.reading || null, hanja: data.hanja || null, ipa: data.ipa || null,
    pronunciation_note: data.pronunciation_note || null, article_slug: slug, context: sentence,
    context_runs: Array.isArray(contextRuns) && contextRuns.length ? contextRuns : null,
  };
}

export function wireSaveButton(data, { word, sentence, slug, anchor, savedTerm, onSaved, pair = null, contextRuns = null, already = false }) {
  const saveBtn = $('#pop-save');
  if (!saveBtn || already) return;
  saveBtn.addEventListener('click', async () => {
    if (isAriaDisabled(saveBtn) || isAlreadySaved(savedTerm, data, word) || isSavePending(data, word, pair)) return;
    setAriaDisabled(saveBtn, true, { busy: true });
    saveBtn.textContent = 'Saving…';
    const termToSave = data.display || data.term || word;
    const lemmaToSave = data.lemma || data.term || word.toLowerCase();
    const pendingKeys = addPendingSaveKeys([lemmaToSave, termToSave, word], pair);
    try {
      const result = await api('/api/word/save', {
        method: 'POST',
        body: buildSavePayload(data, { termToSave, lemmaToSave, slug, sentence, contextRuns }),
      });
      for (const key of pendingKeys) pendingSaveTerms.delete(key);
      addSavedKeys(savedTerm, [lemmaToSave, termToSave, word]);
      const currentAnchor = getPopoverAnchor();
      if (!currentAnchor || currentAnchor === anchor) {
        const activeBtn = $('#pop-save') || saveBtn;
        setAriaDisabled(activeBtn, true, { busy: false });
        activeBtn.textContent = 'Saved';
        activeBtn.classList.remove('primary');
      }
      notifyWordSaved({
        term: termToSave,
        lemma: lemmaToSave,
        word,
        slug: slug || null,
        pair: pair || null,
        stage: 'new',
        entry: data,
      }, onSaved);
      toast(`Saved “${data.lemma || word}”. Your deck now holds ${result.total} ${result.total === 1 ? 'word' : 'words'}.`);
      refreshDuePill();
    } catch (err) {
      for (const key of pendingKeys) pendingSaveTerms.delete(key);
      logWarn('popover-save', 'Failed to save word from popover', err, {
        ...(slug ? { slug } : {}),
        ...(pair?.id ? { pair: pair.id } : {}),
      });
      const currentAnchor = getPopoverAnchor();
      if (!currentAnchor || currentAnchor === anchor) {
        const activeBtn = $('#pop-save') || saveBtn;
        setAriaDisabled(activeBtn, false, { busy: false });
        activeBtn.textContent = 'Save word';
        activeBtn.classList.add('primary');
      }
      toast(err.message, 'err');
    }
  });
}
