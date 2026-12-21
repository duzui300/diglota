import { $ } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { store } from '../lib/state.js';
import { targetCode, targetName } from '../lib/language.js';
import {
  bindWeaveControls,
  renderWeaveControlsHtml,
  weaveExampleHtml,
} from '../lib/weave-controls.js';

export { weaveExampleHtml };

let importOptions = null;

export const importChoice = {
  level: store.get('importLevel', 'auto'),
  ratio: store.get('importRatio', null),
  weave: store.get('importWeave', 'chunk'),
};

export function invalidateImportOptions() {
  importOptions = null;
}

export async function loadImportOptions() {
  if (importOptions) return importOptions;
  importOptions = await api('/api/import/options');
  return importOptions;
}

export function importControlsHtml(options) {
  return renderWeaveControlsHtml(options, importChoice, { targetLabel: targetName(), targetLang: targetCode() });
}

export function wireImportControls(onChange, extraBody = {}) {
  const host = $('#modal-body');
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
