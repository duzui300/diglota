import { $ } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { store } from '../lib/state.js';
import { targetCode, targetName } from '../lib/language.js';
import {
  bindWeaveControls,
  renderWeaveControlsHtml,
  resolveSelectedLevel,
  weaveExampleHtml,
} from '../lib/weave-controls.js';

export { weaveExampleHtml };

let importOptions = null;

export const importChoice = {
  level: store.get('importLevel', 'auto'),
  ratio: store.get('importRatio', null),
  weave: store.get('importWeave', 'chunk'),
};

export function reconcileImportLevel(options) {
  const levels = Array.isArray(options?.levels) ? options.levels : [];
  if (!levels.length) return importChoice.level;
  const resolved = resolveSelectedLevel(importChoice, options);
  if (resolved && resolved !== importChoice.level) {
    importChoice.level = resolved;
    store.set('importLevel', resolved);
    const suggested = (levels.find((level) => level.code === resolved) || {}).suggested_ratio;
    if (typeof suggested === 'number') {
      importChoice.ratio = suggested;
      store.set('importRatio', suggested);
    }
  }
  return importChoice.level;
}

export function getImportOptions() {
  return importOptions;
}

export function applyImportChoice(patch = {}, options = importOptions) {
  const src = patch && typeof patch === 'object' ? patch : {};
  const levels = Array.isArray(options?.levels) ? options.levels : [];
  const weaves = Array.isArray(options?.weaves) ? options.weaves : [];
  const minRatio = typeof options?.min_ratio === 'number' ? options.min_ratio : 0.15;
  const maxRatio = typeof options?.max_ratio === 'number' ? options.max_ratio : 0.75;

  const level = typeof src.level === 'string' ? src.level.trim() : '';
  if (level && (!levels.length || levels.some((item) => item?.code === level))) {
    importChoice.level = level;
    store.set('importLevel', level);
  }

  if (typeof src.ratio === 'number' && Number.isFinite(src.ratio)) {
    const clamped = Math.min(maxRatio, Math.max(minRatio, src.ratio));
    importChoice.ratio = clamped;
    store.set('importRatio', clamped);
  }

  const weave = typeof src.weave === 'string' ? src.weave.trim() : '';
  if (weave && (!weaves.length || weaves.some((item) => item?.code === weave))) {
    importChoice.weave = weave;
    store.set('importWeave', weave);
  }

  if (options) {
    reconcileImportLevel(options);
  }
  return { ...importChoice };
}

export function invalidateImportOptions() {
  importOptions = null;
}

export async function loadImportOptions() {
  if (importOptions) return importOptions;
  importOptions = await api('/api/import/options');
  reconcileImportLevel(importOptions);
  return importOptions;
}

export function importControlsHtml(options) {
  reconcileImportLevel(options);
  return renderWeaveControlsHtml(options, importChoice, { targetLabel: targetName(), targetLang: targetCode() });
}

export function wireImportControls(onChange, extraBody = {}) {
  const host = $('#modal-body');
  reconcileImportLevel(importOptions);
  bindWeaveControls(host, importOptions || {}, importChoice, {
    extraBody,
    targetLang: targetCode(),
    fetchPreview: (body) => api('/api/import/preview', { method: 'POST', body }),
    onChange: () => {
      store.set('importLevel', importChoice.level);
      store.set('importRatio', importChoice.ratio);
      store.set('importWeave', importChoice.weave);
      if (onChange) onChange();
    },
  });
}
