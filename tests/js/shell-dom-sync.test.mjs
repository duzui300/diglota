import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import * as languageFacade from '../../packages/ui/static/js/lib/language.js';
import * as languageState from '../../packages/ui/static/js/lib/language-state.js';
import { syncDuePill, syncLanguageLabels } from '../../packages/ui/static/js/components/shell.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', stopwords: [] };
const ES = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', stopwords: [] };
const FR = { code: 'fr', name: 'French', script: 'latin', direction: 'ltr', stopwords: [] };
const JA = {
  code: 'ja',
  name: 'Japanese',
  script: 'kana',
  direction: 'ltr',
  word_spaced: false,
  stopwords: [],
  reading_aids: [
    { id: 'furigana', kind: 'ruby', label: 'Furigana', default_mode: 'adaptive', applies_to: 'target', modes: ['off', 'adaptive', 'all'] },
    { id: 'shared-aid', kind: 'ruby', label: 'Shared', default_mode: 'off', applies_to: 'both', modes: ['off', 'all'] },
  ],
};
const ZH = {
  code: 'zh',
  name: 'Chinese',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  stopwords: [],
  reading_aids: [
    { id: 'pinyin', kind: 'ruby', label: 'Pinyin', default_mode: 'off', applies_to: 'base', modes: ['off', 'all'] },
    { id: 'target-only-aid', kind: 'ruby', label: 'TargetOnly', default_mode: 'off', applies_to: 'target', modes: ['off', 'all'] },
  ],
};

describe('shell DOM sync ownership', () => {
  it('removes shadow syncLanguageLabels from lib/language-state.js and lib/language.js', () => {
    assert.equal('syncLanguageLabels' in languageState, false);
    assert.equal('syncLanguageLabels' in languageFacade, false);
  });

  it('removes defaultSyncDuePill and $ import from lib/state.js', () => {
    const stateSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/lib/state.js'), 'utf8');
    assert.equal(stateSrc.includes('defaultSyncDuePill'), false);
    assert.equal(stateSrc.includes('defaultSyncLanguageLabels'), false);
    assert.equal(/import\s*\{[^}]*\$\b[^}]*\}\s*from\s*['"]\.\/dom\.js['"]/.test(stateSrc), false);
  });

  it('syncDuePill updates hidden, textContent, and title across all count combinations', () => {
    const prevDoc = globalThis.document;
    const pill = { hidden: true, textContent: '', title: '' };
    const subDue = { hidden: true, textContent: '' };
    globalThis.document = {
      querySelector: (sel) => (sel === '#due-pill' ? pill : (sel === '#sub-tab-due-count' ? subDue : null)),
    };

    try {
      syncDuePill({ due: 3, new_ready: 2 });
      assert.equal(pill.hidden, false);
      assert.equal(pill.textContent, 5);
      assert.equal(pill.title, '3 due, 2 new');
      assert.equal(subDue.hidden, false);
      assert.equal(subDue.textContent, 5);

      syncDuePill({ due: 0, new_ready: 4 });
      assert.equal(pill.title, '4 new ready to review');

      syncDuePill({ due: 7, new_ready: 0 });
      assert.equal(pill.title, '7 due for review');

      syncDuePill({ due: 0, new_ready: 0 });
      assert.equal(pill.hidden, true);
      assert.equal(pill.textContent, 0);
      assert.equal(pill.title, '');
      assert.equal(subDue.hidden, true);
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it('syncLanguageLabels updates document lang, title, mode buttons, profile selects (overwrite-order), and pair switcher', () => {
    const prevDoc = globalThis.document;
    const elements = new Map();
    const makeEl = (id) => {
      const el = { id, textContent: '', title: '', innerHTML: '', value: '', dataset: {} };
      elements.set(id, el);
      return el;
    };
    for (const id of ['btn-mode-fade', 'btn-mode-target', 'player-target-only', 'pair-base', 'pair-target', 'pair-switcher']) {
      makeEl(id);
    }

    globalThis.document = {
      title: 'Diglota',
      documentElement: { lang: '' },
      getElementById: (id) => elements.get(id) || null,
    };

    try {
      languageState.hydrateLanguage({
        profiles: [
          { code: 'en', name: 'English Old' },
          { code: 'en', name: 'English' },
          { code: 'fr', name: 'French' },
        ],
        pairs: [{ id: 'en-fr', base: EN, target: FR }],
        active: 'en-fr',
      });

      syncLanguageLabels();

      assert.equal(globalThis.document.documentElement.lang, 'en');
      assert.equal(globalThis.document.title, 'Diglota: English → French');
      assert.equal(elements.get('btn-mode-fade').textContent, 'Fade English');
      assert.equal(elements.get('btn-mode-fade').title, 'Fade English so French stands out (F)');
      assert.equal(elements.get('btn-mode-target').textContent, 'French only');
      assert.equal(elements.get('btn-mode-target').title, 'Hide English and read only French (E)');
      assert.equal(elements.get('player-target-only').textContent, 'French only');
      assert.equal(elements.get('player-target-only').title, 'Read only French phrases aloud');

      // Overwrite-order dedup in availableProfiles keeps later 'English' over 'English Old'.
      assert.equal(elements.get('pair-base').dataset.profiles, 'en:English|fr:French');
      assert.equal(elements.get('pair-base').value, 'en');
      assert.equal(elements.get('pair-target').value, 'fr');
      assert.equal(elements.get('pair-base').dataset.current, 'en');
      assert.equal(elements.get('pair-target').dataset.current, 'fr');
      assert.equal(elements.get('pair-switcher').value, 'en-fr');
      assert.ok(elements.get('pair-switcher').innerHTML.includes('value="en-fr"'));
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe('language-state decomposed helpers', () => {
  it('hydrateLanguage preserves all six payload shapes', () => {
    const enEs = { id: 'en-es', base: EN, target: ES };
    const enFr = { id: 'en-fr', base: EN, target: FR };
    const enJa = { id: 'en-ja', base: EN, target: JA };
    const zhJa = { id: 'zh-ja', base: ZH, target: JA };

    // 1a. payload.active as string id
    languageState.hydrateLanguage({ pairs: [enEs, enFr], active: 'en-fr' });
    assert.equal(languageState.getLanguagePair().id, 'en-fr');

    // 1b. payload.active as object
    languageState.hydrateLanguage({ active: enJa });
    assert.equal(languageState.getLanguagePair().id, 'en-ja');

    // 2. payload.language as object
    languageState.hydrateLanguage({ language: enEs });
    assert.equal(languageState.getLanguagePair().id, 'en-es');

    // 3. payload.active_pair as string id
    languageState.hydrateLanguage({ languages: [enEs, enFr], active_pair: 'en-fr' });
    assert.equal(languageState.getLanguagePair().id, 'en-fr');

    // 4. payload.pair as object
    languageState.hydrateLanguage({ pair: enJa });
    assert.equal(languageState.getLanguagePair().id, 'en-ja');

    // 5. payload.language_pair as object
    languageState.hydrateLanguage({ language_pair: zhJa });
    assert.equal(languageState.getLanguagePair().id, 'zh-ja');

    // 6. top-level payload with base + target
    languageState.hydrateLanguage(enEs);
    assert.equal(languageState.getLanguagePair().id, 'en-es');
  });

  it('activeReadingAids preserves defaults, deduplication keys, and role filtering', () => {
    // Pair-level reading_aids with defaults and duplicate suppression
    const fromPair = languageState.activeReadingAids({
      id: 'zh-ja',
      base: ZH,
      target: JA,
      reading_aids: [
        { id: 'furigana' },
        { id: 'furigana' },
        { id: 'pinyin', role: 'base', modes: ['off', 'all'] },
        { id: '' },
      ],
    });
    assert.deepEqual(fromPair, [
      {
        id: 'furigana',
        kind: 'ruby',
        label: 'furigana',
        default_mode: 'off',
        applies_to: 'target',
        modes: ['off'],
        lang: 'ja',
        role: 'target',
      },
      {
        id: 'pinyin',
        kind: 'ruby',
        label: 'pinyin',
        default_mode: 'off',
        applies_to: 'target',
        modes: ['off', 'all'],
        lang: 'zh',
        role: 'base',
      },
    ]);

    // Profile-level reading_aids filtered by applies_to
    const fromProfiles = languageState.activeReadingAids({
      id: 'zh-ja',
      base: ZH,
      target: JA,
    });
    assert.deepEqual(
      fromProfiles.map((a) => `${a.id}:${a.lang}:${a.role}`),
      ['furigana:ja:target', 'shared-aid:ja:target', 'pinyin:zh:base'],
    );
  });
});
