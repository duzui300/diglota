import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  findPairById,
  primaryLangSubtag,
  shareReport,
} from '../../packages/ui/static/js/modals/modals.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';

describe('modals.js pure helpers', () => {
  beforeEach(() => {
    hydrateLanguage({
      active: 'en-es',
      pairs: [
        {
          id: 'en-es',
          base: { code: 'en', name: 'English' },
          target: { code: 'es', name: 'Spanish' },
        },
        {
          id: 'en-fr',
          base: { code: 'en', name: 'English' },
          target: { code: 'fr', name: 'French' },
        },
      ],
    });
  });

  it('normalizes BCP-47 language tags in primaryLangSubtag', () => {
    assert.equal(primaryLangSubtag('es-MX'), 'es');
    assert.equal(primaryLangSubtag('  pt_BR  '), 'pt');
    assert.equal(primaryLangSubtag('JA'), 'ja');
    assert.equal(primaryLangSubtag(''), '');
    assert.equal(primaryLangSubtag(null), '');
  });

  it('finds language pairs case-insensitively via findPairById', () => {
    const fr = findPairById('EN-FR');
    assert.ok(fr);
    assert.equal(fr.id, 'en-fr');
    assert.equal(fr.target.name, 'French');

    assert.equal(findPairById(''), null);
    assert.equal(findPairById('de-it'), null);
  });

  it('renders invalid shared lesson reports safely', () => {
    const html = shareReport({ ok: false, error: 'Bad <script>file</script>' });
    assert.match(html, /Not a ready-made lesson/);
    assert.ok(html.includes('Bad &lt;script&gt;file&lt;/script&gt;'));
    assert.ok(!html.includes('<script>'));
  });

  it('renders valid same-pair shared lesson reports with stats, provenance, and safe links', () => {
    const html = shareReport({
      ok: true,
      title: 'Morning <Coffee>',
      author: 'Ada',
      url: 'https://example.com/coffee',
      language_pair: 'en-es',
      level: 'B1',
      anchor_count: 12,
      grammar_count: 3,
      preview: 'A short preview.',
      stats: { words: 350, paragraphs: 5, target_ratio: 0.34 },
      share: { creator: 'Sam', created: '2026-01-01', origin: 'Diglota' },
      known: { total: 10, known: 4, ratio: 0.4 },
      teaches: [{ es: 'café', en: 'coffee' }],
      intact: true,
    });

    assert.ok(html.includes('Morning &lt;Coffee&gt;'));
    assert.ok(html.includes('shared by <strong>Sam</strong> on 2026-01-01 Diglota.'));
    assert.ok(html.includes('English → Spanish'));
    assert.ok(html.includes('350 words'));
    assert.ok(html.includes('34% Spanish'));
    assert.ok(html.includes('5 paragraphs'));
    assert.ok(html.includes('level B1'));
    assert.ok(html.includes('12 vocabulary notes'));
    assert.ok(html.includes('3 grammar notes'));
    assert.ok(html.includes('href="https://example.com/coffee"'));
    assert.ok(html.includes('40%'));
    assert.ok(html.includes('id="share-accept"'));
    assert.ok(!html.includes('id="share-accept-switch"'));
  });

  it('strips unsafe URLs and renders cross-pair, tampered, and duplicate warnings', () => {
    const html = shareReport({
      ok: true,
      title: 'Bonjour',
      author: 'Jean',
      url: 'javascript:alert(1)',
      language_pair: 'en-fr',
      stats: { words: 200, paragraphs: 3, target_ratio: 0.25 },
      intact: false,
      duplicate: { slug: 'bonjour', title: 'Bonjour <1>' },
    });

    assert.ok(!html.includes('javascript:alert(1)'));
    assert.ok(html.includes('import-lang-mismatch'));
    assert.ok(html.includes('id="share-accept-switch"'));
    assert.ok(html.includes('Import &amp; switch to English → French'));
    assert.ok(html.includes('Add without switching'));
    assert.ok(html.includes('edited after export'));
    assert.ok(html.includes('Already in your library'));
    assert.ok(html.includes('Bonjour &lt;1&gt;'));
  });
});
