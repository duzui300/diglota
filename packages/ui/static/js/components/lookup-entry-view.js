import { $, announce, escapeHtml } from '../lib/dom.js';
import { renderInlineAidHtml } from '../lib/inline-aid.js';
import { resolveReadingAidKind } from '../lib/markdown.js';
import { speak } from '../lib/speech.js';
import { baseTextAttrs, readingTextAttrs, targetTextAttrs } from '../lib/language.js';
import { statusInfo } from '../lib/state.js';
import { placePopover, setPopoverBusy } from './popover-shell.js';
import { isAlreadySaved, isSavePending, wireSaveButton } from './popover-save.js';

export function renderLookupFailure(pop, anchor, { message, detail, retryable, onRetry }) {
  setPopoverBusy(false);
  $('#pop-sub').textContent = '';
  const detailHtml = detail
    ? `<div class="muted small" style="margin-top:4px;opacity:.8">${escapeHtml(detail)}</div>`
    : '';
  $('#pop-body').innerHTML = `<div class="muted small">${escapeHtml(message)}</div>${detailHtml}`;
  if (retryable) {
    $('#pop-actions').innerHTML = '<button type="button" class="btn sm ghost" id="pop-retry">Retry</button>';
    $('#pop-retry')?.addEventListener('click', onRetry);
  }
  placePopover(pop, anchor);
  announce(`Lookup failed: ${message}`, { politeness: 'assertive' });
}

export function buildEntryBodyHtml(data, provisional, pair = null) {
  const p = pair || undefined;
  const langDir = targetTextAttrs(p);
  const baseAttrs = baseTextAttrs(p);
  const bits = [];
  if (data.looked_up_before > 1) {
    bits.push(`<div class="nudge">You have looked this up ${data.looked_up_before} times.
      It is probably worth saving.</div>`);
  }
  const readingKind = data.reading ? resolveReadingAidKind(data.reading, p) : '';
  const aidBits = [
    data.reading ? `<span class="popover-aid popover-reading aid-${escapeHtml(readingKind)}" ${readingTextAttrs(data.reading, p)}>${escapeHtml(data.reading)}</span>` : '',
    data.hanja ? `<span class="popover-aid popover-hanja aid-hanja" lang="zh-Hant">${escapeHtml(data.hanja)}</span>` : '',
    data.ipa ? `<span class="popover-aid popover-ipa aid-ipa">${escapeHtml(data.ipa)}</span>` : '',
  ].filter(Boolean);
  if (aidBits.length) bits.push(`<div class="popover-aids">${aidBits.join('')}</div>`);
  if (data.pronunciation_note) bits.push(`<div class="popover-pron-note" ${baseAttrs}>${escapeHtml(data.pronunciation_note)}</div>`);
  if (data.gloss) bits.push(`<div class="gloss-big" ${baseAttrs}>${escapeHtml(data.gloss)}</div>`);
  if (data.sense) bits.push(`<div class="small muted" ${baseAttrs}>${escapeHtml(data.sense)}</div>`);
  if (data.note) bits.push(`<div style="margin-top:8px" ${baseAttrs}>${escapeHtml(data.note)}</div>`);
  if (data.example) {
    bits.push(`<div class="popover-example-block" style="margin-top:10px">
      <div class="popover-example-row">
        <div class="ex" ${langDir}>${renderInlineAidHtml(data.example, p)}</div>
        <button type="button" class="btn ghost xs pop-ex-hear" id="pop-ex-say" aria-label="Hear example sentence" title="Hear example sentence">Hear</button>
      </div>
      <div class="ex-en" ${baseAttrs}>${escapeHtml(data.example_en || '')}</div></div>`);
  }
  if (data.related && data.related.length) {
    bits.push(`<div style="margin-top:9px" class="small muted">also: ${data.related.map((term) => `<span ${langDir}>${renderInlineAidHtml(term, p)}</span>`).join(', ')}</div>`);
  }
  if (provisional) {
    bits.push('<div class="loading" style="margin-top:8px"><span class="spinner" aria-hidden="true"></span> full entry</div>');
  }
  return bits.join('') || '<div class="muted small">No entry.</div>';
}

export function formatEntrySource(source) {
  if (!source) return '';
  if (source === 'your deck') return 'from your deck';
  return source === 'focus' ? 'from this lesson' : `from ${source}`;
}

export function renderEntryActions(
  data,
  { word, sentence, slug, anchor, savedTerm, provisional, onSaved, pair = null, contextRuns = null, onDeepLookup = null, onExplain = null },
) {
  const already = isAlreadySaved(savedTerm, data, word);
  const saving = !already && isSavePending(data, word, pair);
  const disabled = already || saving;
  const label = already ? 'Saved' : (saving ? 'Saving…' : 'Save word');
  const saveBtnHtml = `<button type="button" class="btn sm ${already ? '' : 'primary'}" id="pop-save"${disabled ? ' aria-disabled="true"' : ''}${saving ? ' aria-busy="true"' : ''}>${label}</button>`;
  const speakOpts = pair ? { role: 'target', pair } : 'target';
  if (provisional) {
    $('#pop-actions').innerHTML = `${saveBtnHtml}<button type="button" class="btn sm ghost" id="pop-say">Hear it</button>`;
    $('#pop-say').addEventListener('click', () => speak(data.display || word, speakOpts));
    wireSaveButton(data, { word, sentence, slug, anchor, savedTerm, onSaved, pair, contextRuns, already });
    return;
  }
  const fromCorpus = !data.model && !data.error;
  const canDeepLookup = fromCorpus && statusInfo?.llm?.lookup?.ready !== false;
  const canExplain = statusInfo?.llm?.ready !== false;
  $('#pop-actions').innerHTML = `${saveBtnHtml}
    <button type="button" class="btn sm ghost" id="pop-say">Hear it</button>
    ${canDeepLookup ? '<button type="button" class="btn sm ghost" id="pop-deep" title="Ask the tutor for the lemma, an example and a note">Full entry</button>' : ''}
    ${canExplain ? '<button type="button" class="btn sm ghost" id="pop-explain">Explain</button>' : ''}`;
  if (onDeepLookup) {
    $('#pop-deep')?.addEventListener('click', () => onDeepLookup());
  }
  if (onExplain) {
    $('#pop-explain')?.addEventListener('click', () => onExplain());
  }
  $('#pop-say').addEventListener('click', () => speak(data.display || word, speakOpts));
  wireSaveButton(data, { word, sentence, slug, anchor, savedTerm, onSaved, pair, contextRuns, already });
}
