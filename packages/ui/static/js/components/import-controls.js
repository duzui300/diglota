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
