import { $, $$, escapeHtml, syncToggleGroup } from './dom.js';
import { logWarn } from './diag.js';

/* The weave examples come from the tutor's own instructions, where a gloss is
   written (*like this*) so the model marks it in italics. That convention is
   useful in the prompt and not in the dialog, so it is rendered rather than
   shown as asterisks. */
export function weaveExampleHtml(text, targetLang = '') {
  const langAttr = targetLang ? ` lang="${escapeHtml(targetLang)}"` : '';
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, `<strong${langAttr}>$1</strong>`)
    .replace(/\(\*(.+?)\*\)/g, '(<em>$1</em>)');
}

function weaveModeSectionHtml(options, choice, targetLang = '') {
  const weaves = options.weaves || [];
  if (weaves.length < 2) return '';
  const chosen = weaves.find((w) => w.code === choice.weave) || weaves[0];
  return `
    <fieldset class="field">
      <legend>How should the two languages mix?</legend>
      <div class="chips" id="weave-chips" role="group" aria-label="How the two languages mix">
        ${weaves.map((weave) => {
          const active = weave.code === chosen.code;
          return `
          <button type="button" class="choice ${active ? 'active' : ''}"
                  data-weave="${escapeHtml(weave.code)}" aria-pressed="${active ? 'true' : 'false'}"
                  title="${escapeHtml(weave.blurb)}">
            <span class="choice-name">${escapeHtml(weave.name)}</span>
          </button>`;
        }).join('')}
      </div>
      <p class="small muted" id="weave-blurb" style="margin:8px 0 6px">${escapeHtml(chosen.blurb)}</p>
      <pre class="weave-example" id="weave-example">${weaveExampleHtml(chosen.example, targetLang)}</pre>
    </fieldset>`;
}

export function renderWeaveControlsHtml(options, choice, { targetLabel = 'target language', targetLang = '' } = {}) {
  const selected = choice.level || options.default_level;
  const preset = (options.amounts || []).find((a) => Math.abs(a.ratio - (choice.ratio ?? -1)) < 0.001);
  const ratio = choice.ratio ?? ((options.levels || []).find((l) => l.code === selected) || {}).suggested_ratio
    ?? 0.38;
  const pct = Math.round(ratio * 100);
  return `
    <fieldset class="field">
      <legend>What level should the ${escapeHtml(targetLabel)} be?</legend>
      <div class="chips" id="level-chips" role="group" aria-label="${escapeHtml(targetLabel)} level">
        ${(options.levels || []).map((level) => {
          const active = level.code === selected;
          return `
          <button type="button" class="choice ${active ? 'active' : ''}"
                  data-level="${escapeHtml(level.code)}" aria-pressed="${active ? 'true' : 'false'}"
                  title="${escapeHtml(level.grammar)}">
            <span class="choice-code">${escapeHtml(level.code === 'auto' ? 'Auto' : level.code)}</span>
            <span class="choice-name">${escapeHtml(level.name)}</span>
          </button>`;
        }).join('')}
      </div>
    </fieldset>
    <div class="field">
      <label for="import-ratio">How much ${escapeHtml(targetLabel)}?
        <span class="ratio-value" id="ratio-value">${pct}%</span></label>
      <input type="range" id="import-ratio" min="${Math.round((options.min_ratio ?? 0.15) * 100)}"
             max="${Math.round((options.max_ratio ?? 0.75) * 100)}" step="1" value="${pct}"
             aria-valuetext="${pct}%">
      <div class="chips tight" id="amount-chips" role="group" aria-label="${escapeHtml(targetLabel)} amount presets">
        ${(options.amounts || []).map((a) => {
          const active = Boolean(preset && preset.label === a.label);
          return `
          <button type="button" class="choice sm ${active ? 'active' : ''}"
                  data-amount="${escapeHtml(a.ratio)}" aria-pressed="${active ? 'true' : 'false'}"
                  title="${escapeHtml(a.note)}">${escapeHtml(a.label)}</button>`;
        }).join('')}
      </div>
    </div>
    ${weaveModeSectionHtml(options, choice, targetLang)}
    <p class="import-preview" id="import-preview" role="status" aria-live="polite"></p>`;
}

export function bindWeaveControls(
  root,
  options,
  choice,
  { fetchPreview, onChange, extraBody = {}, targetLang = '', initialPreview = null } = {},
) {
  if (!root) return { refresh: async () => {} };

  let previewSeq = 0;

  const notifyChange = () => {
    if (typeof onChange === 'function') onChange(choice);
  };

  const syncRatioUi = (pct) => {
    const label = $('#ratio-value', root);
    if (label) label.textContent = `${pct}%`;
    const slider = $('#import-ratio', root);
    if (slider) {
      slider.value = pct;
      if (typeof slider.setAttribute === 'function') {
        slider.setAttribute('aria-valuetext', `${pct}%`);
      }
    }
  };

  const applyPreview = (preview) => {
    if (!preview) return;
    const box = $('#import-preview', root);
    if (box && preview.description !== undefined) box.textContent = preview.description;
    if (typeof preview.ratio === 'number') {
      syncRatioUi(Math.round(preview.ratio * 100));
    }
  };

  const refresh = async () => {
    const seq = ++previewSeq;
    if (typeof fetchPreview === 'function') {
      try {
        const preview = await fetchPreview({
          level: choice.level,
          ratio: choice.ratio,
          weave: choice.weave,
          ...extraBody,
        });
        if (seq !== previewSeq) return;
        applyPreview(preview);
      } catch (err) {
        logWarn('weave-controls', 'Import preview request failed', err);
      }
    }
  };

  $$('[data-level]', root).forEach((button) => button.addEventListener('click', () => {
    choice.level = button.dataset.level;
    const suggested = ((options.levels || []).find((l) => l.code === choice.level) || {}).suggested_ratio;
    if (suggested) {
      choice.ratio = suggested;
      syncRatioUi(Math.round(suggested * 100));
    }
    syncToggleGroup($$('[data-level]', root), (b) => b.dataset.level === choice.level);
    syncToggleGroup($$('[data-amount]', root), () => false);
    notifyChange();
    refresh();
  }));

  $$('[data-amount]', root).forEach((button) => button.addEventListener('click', () => {
    choice.ratio = parseFloat(button.dataset.amount);
    syncRatioUi(Math.round(choice.ratio * 100));
    syncToggleGroup($$('[data-amount]', root), button);
    notifyChange();
    refresh();
  }));

  $$('[data-weave]', root).forEach((button) => button.addEventListener('click', () => {
    choice.weave = button.dataset.weave;
    const chosen = (options.weaves || []).find((w) => w.code === choice.weave);
    syncToggleGroup($$('[data-weave]', root), button);
    const blurb = $('#weave-blurb', root);
    if (blurb && chosen) blurb.textContent = chosen.blurb;
    const example = $('#weave-example', root);
    if (example && chosen) example.innerHTML = weaveExampleHtml(chosen.example, targetLang);
    notifyChange();
    refresh();
  }));

  const slider = $('#import-ratio', root);
  if (slider) {
    slider.addEventListener('input', () => {
      previewSeq += 1;
      choice.ratio = Number(slider.value) / 100;
      const pct = Math.round(Number(slider.value));
      const label = $('#ratio-value', root);
      if (label) label.textContent = `${pct}%`;
      if (typeof slider.setAttribute === 'function') {
        slider.setAttribute('aria-valuetext', `${pct}%`);
      }
      syncToggleGroup($$('[data-amount]', root), () => false);
      notifyChange();
    });
    slider.addEventListener('change', () => {
      choice.ratio = Number(slider.value) / 100;
      const pct = Math.round(Number(slider.value));
      if (typeof slider.setAttribute === 'function') {
        slider.setAttribute('aria-valuetext', `${pct}%`);
      }
      notifyChange();
      refresh();
    });
  }

  if (initialPreview) {
    applyPreview(initialPreview);
  } else {
    refresh();
  }
  return { refresh };
}
