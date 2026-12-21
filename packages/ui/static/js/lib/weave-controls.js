import { $, $$, escapeHtml } from './dom.js';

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
    <div class="field">
      <label>How should the two languages mix?</label>
      <div class="chips" id="weave-chips">
        ${weaves.map((weave) => `
          <button type="button" class="choice ${weave.code === chosen.code ? 'active' : ''}"
                  data-weave="${escapeHtml(weave.code)}" title="${escapeHtml(weave.blurb)}">
            <span class="choice-name">${escapeHtml(weave.name)}</span>
          </button>`).join('')}
      </div>
      <p class="small muted" id="weave-blurb" style="margin:8px 0 6px">${escapeHtml(chosen.blurb)}</p>
      <pre class="weave-example" id="weave-example">${weaveExampleHtml(chosen.example, targetLang)}</pre>
    </div>`;
}

export function renderWeaveControlsHtml(options, choice, { targetLabel = 'target language', targetLang = '' } = {}) {
  const selected = choice.level || options.default_level;
  const preset = (options.amounts || []).find((a) => Math.abs(a.ratio - (choice.ratio ?? -1)) < 0.001);
  const ratio = choice.ratio ?? ((options.levels || []).find((l) => l.code === selected) || {}).suggested_ratio
    ?? 0.38;
  return `
    <div class="field">
      <label>What level should the ${escapeHtml(targetLabel)} be?</label>
      <div class="chips" id="level-chips">
        ${(options.levels || []).map((level) => `
          <button type="button" class="choice ${level.code === selected ? 'active' : ''}"
                  data-level="${escapeHtml(level.code)}" title="${escapeHtml(level.grammar)}">
            <span class="choice-code">${escapeHtml(level.code === 'auto' ? 'Auto' : level.code)}</span>
            <span class="choice-name">${escapeHtml(level.name)}</span>
          </button>`).join('')}
      </div>
    </div>
    <div class="field">
      <label for="import-ratio">How much ${escapeHtml(targetLabel)}?
        <span class="ratio-value" id="ratio-value">${Math.round(ratio * 100)}%</span></label>
      <input type="range" id="import-ratio" min="${Math.round((options.min_ratio ?? 0.15) * 100)}"
             max="${Math.round((options.max_ratio ?? 0.75) * 100)}" step="1" value="${Math.round(ratio * 100)}">
      <div class="chips tight" id="amount-chips">
        ${(options.amounts || []).map((a) => `
          <button type="button" class="choice sm ${preset && preset.label === a.label ? 'active' : ''}"
                  data-amount="${escapeHtml(a.ratio)}" title="${escapeHtml(a.note)}">${escapeHtml(a.label)}</button>`).join('')}
      </div>
    </div>
    ${weaveModeSectionHtml(options, choice, targetLang)}
    <p class="import-preview" id="import-preview" role="status" aria-live="polite"></p>`;
}

export function bindWeaveControls(root, options, choice, { fetchPreview, onChange, extraBody = {}, targetLang = '' } = {}) {
  if (!root) return { refresh: async () => {} };

  let previewSeq = 0;

  const notifyChange = () => {
    if (typeof onChange === 'function') onChange(choice);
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
        if (preview) {
          const box = $('#import-preview', root);
          if (box && preview.description !== undefined) box.textContent = preview.description;
          if (typeof preview.ratio === 'number') {
            const pct = Math.round(preview.ratio * 100);
            const label = $('#ratio-value', root);
            if (label) label.textContent = `${pct}%`;
            const slider = $('#import-ratio', root);
            if (slider) slider.value = pct;
          }
        }
      } catch { /* preview is informational; weaving still proceeds */ }
    }
  };

  $$('[data-level]', root).forEach((button) => button.addEventListener('click', () => {
    choice.level = button.dataset.level;
    const suggested = ((options.levels || []).find((l) => l.code === choice.level) || {}).suggested_ratio;
    if (suggested) {
      choice.ratio = suggested;
      const pct = Math.round(suggested * 100);
      const label = $('#ratio-value', root);
      if (label) label.textContent = `${pct}%`;
      const slider = $('#import-ratio', root);
      if (slider) slider.value = pct;
    }
    $$('[data-level]', root).forEach((b) => b.classList.toggle('active', b.dataset.level === choice.level));
    $$('[data-amount]', root).forEach((b) => b.classList.remove('active'));
    notifyChange();
    refresh();
  }));

  $$('[data-amount]', root).forEach((button) => button.addEventListener('click', () => {
    choice.ratio = parseFloat(button.dataset.amount);
    const pct = Math.round(choice.ratio * 100);
    const label = $('#ratio-value', root);
    if (label) label.textContent = `${pct}%`;
    const slider = $('#import-ratio', root);
    if (slider) slider.value = pct;
    $$('[data-amount]', root).forEach((b) => b.classList.toggle('active', b === button));
    notifyChange();
    refresh();
  }));

  $$('[data-weave]', root).forEach((button) => button.addEventListener('click', () => {
    choice.weave = button.dataset.weave;
    const chosen = (options.weaves || []).find((w) => w.code === choice.weave);
    $$('[data-weave]', root).forEach((b) => b.classList.toggle('active', b === button));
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
      const label = $('#ratio-value', root);
      if (label) label.textContent = `${slider.value}%`;
      $$('[data-amount]', root).forEach((b) => b.classList.remove('active'));
      notifyChange();
    });
    slider.addEventListener('change', () => {
      choice.ratio = Number(slider.value) / 100;
      notifyChange();
      refresh();
    });
  }

  refresh();
  return { refresh };
}
