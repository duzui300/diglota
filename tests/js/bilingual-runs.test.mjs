import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

import {
  CLOSING_PUNCT_RE,
  OPENING_PUNCT_RE,
  PUNCT_ONLY_RE,
  extractContextRuns,
  extractSelectionBilingual,
  joinRunText,
  sentenceRuns,
} from '../../packages/ui/static/js/lib/bilingual-runs.js';
import * as domMod from '../../packages/ui/static/js/lib/dom.js';
import { mdBlock, mdInline } from '../../packages/ui/static/js/lib/markdown.js';
import { setLanguagePair } from '../../packages/ui/static/js/lib/language.js';
import { sentenceContextAround } from '../../packages/ui/static/js/views/reader/prose-renderer.js';

const EN_ES_PAIR = {
  id: 'en-es',
  label: 'English → Spanish',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  target: { code: 'es', name: 'Spanish', script: 'latin', word_spaced: true },
};

const EN_JA_PAIR = {
  id: 'en-ja',
  label: 'English → Japanese',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  target: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false },
};

const EN_ZH_PAIR = {
  id: 'en-zh',
  label: 'English → Chinese',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  target: { code: 'zh', name: 'Chinese', script: 'cjk', word_spaced: false },
};

function makeNode({
  nodeType = 1,
  tagName = 'SPAN',
  classList = [],
  textContent = '',
  children = [],
  attrs = {},
} = {}) {
  const classes = new Set(classList);
  const attrMap = new Map(Object.entries(attrs));

  const node = {
    nodeType,
    tagName: nodeType === 1 ? tagName.toUpperCase() : undefined,
    _text: textContent,
    childNodes: [],
    parentElement: null,
    parentNode: null,
    classList: {
      contains: (cls) => classes.has(cls),
      add: (cls) => classes.add(cls),
      remove: (cls) => classes.delete(cls),
    },
    get children() {
      return this.childNodes.filter((c) => c.nodeType === 1);
    },
    get textContent() {
      if (this.nodeType === 3) return this._text;
      if (!this.childNodes.length) return this._text;
      return this.childNodes.map((c) => c.textContent).join('');
    },
    set textContent(v) {
      this._text = String(v ?? '');
      this.childNodes = [];
    },
    setAttribute(k, v) {
      attrMap.set(k, String(v));
    },
    getAttribute(k) {
      return attrMap.has(k) ? attrMap.get(k) : null;
    },
    hasAttribute(k) {
      return attrMap.has(k);
    },
    removeAttribute(k) {
      attrMap.delete(k);
    },
    matches(selector) {
      if (this.nodeType !== 1) return false;
      const parts = selector.split(',').map((s) => s.trim()).filter(Boolean);
      return parts.some((sel) => {
        if (sel.startsWith('[')) {
          const name = sel.slice(1, -1);
          return attrMap.has(name);
        }
        if (sel.startsWith('.')) return classes.has(sel.slice(1));
        return String(this.tagName || '').toLowerCase() === sel.toLowerCase();
      });
    },
    closest(selector) {
      let cur = this.nodeType === 1 ? this : this.parentElement;
      while (cur) {
        if (cur.matches(selector)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    contains(other) {
      if (other === this) return true;
      for (const child of this.childNodes) {
        if (child.contains(other)) return true;
      }
      return false;
    },
    querySelectorAll(selector) {
      const out = [];
      const walk = (el) => {
        for (const ch of el.childNodes) {
          if (ch.nodeType === 1) {
            if (ch.matches(selector)) out.push(ch);
            walk(ch);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    },
    remove() {
      if (!this.parentNode) return;
      const idx = this.parentNode.childNodes.indexOf(this);
      if (idx >= 0) this.parentNode.childNodes.splice(idx, 1);
      this.parentNode = null;
      this.parentElement = null;
    },
    cloneNode(deep = false) {
      const clonedChildren = deep ? this.childNodes.map((c) => c.cloneNode(true)) : [];
      return makeNode({
        nodeType: this.nodeType,
        tagName: this.tagName || 'SPAN',
        classList: [...classes],
        textContent: this._text,
        children: clonedChildren,
        attrs: Object.fromEntries(attrMap.entries()),
      });
    },
  };

  for (const child of children) {
    child.parentNode = node;
    child.parentElement = node;
    node.childNodes.push(child);
  }
  return node;
}

function makeText(text) {
  return makeNode({ nodeType: 3, textContent: text });
}

function makeFullSelection(root) {
  return {
    isCollapsed: false,
    rangeCount: 1,
    getRangeAt: () => ({
      collapsed: false,
      commonAncestorContainer: root,
      startContainer: root,
      startOffset: 0,
      endContainer: root,
      endOffset: root.childNodes.length,
      intersectsNode: () => true,
    }),
  };
}

function installMockTreeWalker() {
  const prevDocument = globalThis.document;
  const prevNodeFilter = globalThis.NodeFilter;
  globalThis.NodeFilter = { SHOW_TEXT: 4 };
  globalThis.document = {
    createTreeWalker(root) {
      const textNodes = [];
      const walk = (n) => {
        if (!n) return;
        if (n.nodeType === 3) {
          textNodes.push(n);
          return;
        }
        for (const ch of n.childNodes || []) walk(ch);
      };
      walk(root);
      let idx = -1;
      return {
        nextNode() {
          idx += 1;
          return idx < textNodes.length ? textNodes[idx] : null;
        },
      };
    },
  };
  return () => {
    globalThis.document = prevDocument;
    globalThis.NodeFilter = prevNodeFilter;
  };
}

afterEach(() => {
  setLanguagePair(EN_ES_PAIR);
});

describe('bilingual-runs.js unified run extraction', () => {
  it('joins Latin, CJK, and opening/closing punctuation consistently via joinRunText', () => {
    assert.equal(PUNCT_ONLY_RE.test('...'), true);
    assert.equal(CLOSING_PUNCT_RE.test('。'), true);
    assert.equal(OPENING_PUNCT_RE.test('“'), true);

    // Latin word-spaced joins
    assert.equal(joinRunText('el', 'gato', 'target', EN_ES_PAIR), 'el gato');
    assert.equal(joinRunText('el gato', ',', 'target', EN_ES_PAIR), 'el gato,');
    assert.equal(joinRunText('“', 'hola', 'target', EN_ES_PAIR), '“hola');
    assert.equal(joinRunText('¡', 'buenos días', 'target', EN_ES_PAIR), '¡buenos días');
    assert.equal(joinRunText('el (', 'gato', 'target', EN_ES_PAIR), 'el (gato');
    assert.equal(joinRunText('el (gato', ')', 'target', EN_ES_PAIR), 'el (gato)');

    // CJK non-spaced joins insert zero ASCII spaces
    assert.equal(joinRunText('東京', 'に行く', 'target', EN_JA_PAIR), '東京に行く');
    assert.equal(joinRunText('「', '東京', 'target', EN_JA_PAIR), '「東京');
    assert.equal(joinRunText('「東京', '」', 'target', EN_JA_PAIR), '「東京」');
    assert.equal(joinRunText('今天', '去公园', 'target', EN_ZH_PAIR), '今天去公园');

    // Arabic and Indic closing punctuation attach without a leading space
    assert.equal(CLOSING_PUNCT_RE.test('؟'), true);
    assert.equal(CLOSING_PUNCT_RE.test('،'), true);
    assert.equal(CLOSING_PUNCT_RE.test('؛'), true);
    assert.equal(CLOSING_PUNCT_RE.test('।'), true);
    assert.equal(joinRunText('مرحبا', '؟', 'target', EN_ES_PAIR), 'مرحبا؟');
    assert.equal(joinRunText('مرحبا', '،', 'target', EN_ES_PAIR), 'مرحبا،');
    assert.equal(joinRunText('नमस्ते', '।', 'target', EN_ES_PAIR), 'नमस्ते।');
  });

  it('extractSelectionBilingual handles CJK, opening/closing punctuation, and STRIP_AID_SELECTOR stripping', () => {
    setLanguagePair(EN_JA_PAIR);
    const jaSent = makeNode({
      classList: ['sent'],
      children: [
        makeNode({ tagName: 'BUTTON', classList: ['sent-play'], children: [makeText('▸')] }),
        makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('I went to ')] }),
        makeNode({
          classList: ['es'],
          tagName: 'BDI',
          children: [
            makeText('「'),
            makeNode({
              tagName: 'RUBY',
              children: [
                makeText('東京'),
                makeNode({ tagName: 'RP', children: [makeText('(')] }),
                makeNode({ tagName: 'RT', classList: ['reading-aid'], children: [makeText('とうきょう')] }),
                makeNode({ tagName: 'RP', children: [makeText(')')] }),
              ],
            }),
            makeNode({ classList: ['ipa-cue'], children: [makeText('/toːkjoː/')] }),
          ],
        }),
        makeNode({ classList: ['gloss'], children: [makeText('Tokyo')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('に行く'), makeText('」'), makeText('。')] }),
      ],
    });

    const jaRes = extractSelectionBilingual(makeFullSelection(jaSent), { pair: EN_JA_PAIR });
    assert.equal(jaRes.text, 'I went to 「東京に行く」。');
    assert.deepEqual(jaRes.runs, [
      { role: 'base', text: 'I went to' },
      { role: 'target', text: '「東京に行く」。' },
    ]);

    // Latin opening & closing quotes across spans
    setLanguagePair(EN_ES_PAIR);
    const esSent = makeNode({
      classList: ['sent'],
      children: [
        makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('She said ')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('“'), makeText('hola'), makeText('”')] }),
        makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('.')] }),
      ],
    });
    const esRes = extractSelectionBilingual(makeFullSelection(esSent), { pair: EN_ES_PAIR });
    assert.deepEqual(esRes.runs, [
      { role: 'base', text: 'She said' },
      { role: 'target', text: '“hola”.' },
    ]);
  });

  it('extractContextRuns and sentenceContextAround preserve CJK spacing, punctuation, and strip aids', () => {
    const restore = installMockTreeWalker();
    try {
      setLanguagePair(EN_JA_PAIR);
      const targetWord = makeNode({
        classList: ['w'],
        children: [
          makeNode({
            tagName: 'RUBY',
            children: [
              makeText('東京'),
              makeNode({ tagName: 'RP', children: [makeText('(')] }),
              makeNode({ tagName: 'RT', classList: ['reading-aid'], children: [makeText('とうきょう')] }),
              makeNode({ tagName: 'RP', children: [makeText(')')] }),
            ],
          }),
        ],
      });
      const jaSent = makeNode({
        classList: ['sent'],
        children: [
          makeNode({ tagName: 'BUTTON', classList: ['sent-play'], children: [makeText('▸')] }),
          makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('She visited ')] }),
          makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('「'), targetWord] }),
          makeNode({ classList: ['gloss'], children: [makeText('Tokyo')] }),
          makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('に行く'), makeText('」'), makeText('。')] }),
        ],
      });

      // Direct extractContextRuns on unstripped subtree skips STRIP_AID_SELECTOR nodes too
      const directRuns = extractContextRuns(jaSent, 0, jaSent.textContent.length, { pair: EN_JA_PAIR });
      assert.deepEqual(directRuns, [
        { role: 'base', text: 'She visited' },
        { role: 'target', text: '「東京に行く」。' },
      ]);

      // sentenceContextAround clones, strips aids, and returns matching text & runs
      const ctx = sentenceContextAround(targetWord);
      assert.equal(ctx.text, 'She visited 「東京に行く」。');
      assert.deepEqual(ctx.runs, [
        { role: 'base', text: 'She visited' },
        { role: 'target', text: '「東京に行く」。' },
      ]);

      // Latin sentence with opening & closing punctuation inside multi-sentence paragraph
      setLanguagePair(EN_ES_PAIR);
      const esWord = makeNode({ classList: ['w'], children: [makeText('gato')] });
      const para = makeNode({
        tagName: 'P',
        children: [
          makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('First sentence. ')] }),
          makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('Look at ')] }),
          makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('('), makeText('el'), makeText(' '), esWord, makeText(')')] }),
          makeNode({ classList: ['gloss'], children: [makeText('the cat')] }),
          makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('! Next one.')] }),
        ],
      });
      const esCtx = sentenceContextAround(esWord);
      assert.equal(esCtx.text, 'Look at (el gato)!');
      assert.deepEqual(esCtx.runs, [
        { role: 'base', text: 'Look at' },
        { role: 'target', text: '(el gato)!' },
      ]);
      // Ensure paragraph reference used
      assert.ok(para.childNodes.length > 0);
    } finally {
      restore();
    }
  });

  it('sentenceRuns uses STRIP_AID_SELECTOR and matches selection/context spacing for Latin and CJK', () => {
    setLanguagePair(EN_ZH_PAIR);
    const zhSent = makeNode({
      classList: ['sent'],
      children: [
        makeNode({ tagName: 'BUTTON', classList: ['sent-play'], children: [makeText('▸')] }),
        makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('Today ')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('「')] }),
        makeNode({
          classList: ['es'],
          tagName: 'BDI',
          children: [
            makeNode({
              tagName: 'RUBY',
              children: [
                makeText('今天'),
                makeNode({ tagName: 'RP', children: [makeText('(')] }),
                makeNode({ tagName: 'RT', children: [makeText('jīntiān')] }),
                makeNode({ tagName: 'RP', children: [makeText(')')] }),
              ],
            }),
          ],
        }),
        makeNode({ tagName: 'RT', children: [makeText('direct-rt-aid')] }),
        makeNode({ tagName: 'RP', children: [makeText('(')] }),
        makeNode({ classList: ['gloss'], children: [makeText('today')] }),
        makeNode({ classList: ['ipa-cue'], children: [makeText('/tɕin/')] }),
        makeNode({ classList: ['reading-aid'], children: [makeText('aid')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('去公园')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('」')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('。')] }),
      ],
    });

    const zhRuns = sentenceRuns(zhSent, { pair: EN_ZH_PAIR });
    assert.deepEqual(
      zhRuns.map(({ role, text }) => ({ role, text })),
      [
        { role: 'base', text: 'Today' },
        { role: 'target', text: '「今天去公园」。' },
      ],
    );

    const targetOnlyRuns = sentenceRuns(zhSent, { targetOnly: true, pair: EN_ZH_PAIR });
    assert.deepEqual(
      targetOnlyRuns.map(({ role, text }) => ({ role, text })),
      [{ role: 'target', text: '「今天去公园」。' }],
    );

    // Latin opening/closing punctuation consistency across all 3 extractors
    setLanguagePair(EN_ES_PAIR);
    const latinSent = makeNode({
      classList: ['sent'],
      children: [
        makeNode({ tagName: 'BUTTON', classList: ['sent-play'], children: [makeText('▸')] }),
        makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('He said')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('“')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('el')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('gato')] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [makeText('”')] }),
        makeNode({ classList: ['en'], tagName: 'BDI', children: [makeText('.')] }),
      ],
    });
    const expected = [
      { role: 'base', text: 'He said' },
      { role: 'target', text: '“el gato”.' },
    ];
    assert.deepEqual(
      sentenceRuns(latinSent, { pair: EN_ES_PAIR }).map(({ role, text }) => ({ role, text })),
      expected,
    );
    assert.deepEqual(
      extractSelectionBilingual(makeFullSelection(latinSent), { pair: EN_ES_PAIR }).runs,
      expected,
    );
    assert.deepEqual(
      extractContextRuns(latinSent, 0, latinSent.textContent.length, { pair: EN_ES_PAIR }),
      expected,
    );
  });

  it('keeps slim dom.js free of extracted UI-only exports while markdown.js renders ruby and blocks safely', () => {
    assert.equal('extractSelectionBilingual' in domMod, false);
    assert.equal('mdInline' in domMod, false);
    assert.equal('mdBlock' in domMod, false);
    assert.equal('toast' in domMod, false);
    assert.equal('bindConfirmAction' in domMod, false);

    assert.equal(
      mdInline('{食|た}べる **será** *volverse* `code`'),
      '<ruby class="aid-furigana">食<rp>(</rp><rt class="reading-aid">た</rt><rp>)</rp></ruby>べる <strong>será</strong> <em>volverse</em> <code>code</code>',
    );
    assert.equal(
      mdBlock('- **Note:** hello\nPlain line'),
      '<div class="li"><strong>Note:</strong> hello</div><div>Plain line</div>',
    );
  });

  it('extractSelectionBilingual handles single-text-node slicing, fallback inBounds, throwing intersectsNode, and getRangeAt fallback', () => {
    setLanguagePair(EN_ES_PAIR);

    // Single text node range with clamped offsets
    const singleText = makeText('hola mundo');
    makeNode({ classList: ['es'], tagName: 'BDI', children: [singleText] });
    const singleSel = {
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: singleText,
        startContainer: singleText,
        startOffset: 0,
        endContainer: singleText,
        endOffset: 4,
      }),
    };
    assert.deepEqual(extractSelectionBilingual(singleSel, { pair: EN_ES_PAIR }), {
      text: 'hola',
      runs: [{ role: 'target', text: 'hola' }],
    });

    // Multi-node range without intersectsNode uses inBounds fallback and clamps start/end offsets
    const beforeText = makeText('ignored ');
    const startText = makeText('say hola ');
    const aidText = makeText('gloss-text');
    const endText = makeText('mundo trailing');
    const afterText = makeText(' never-reached');
    const container = makeNode({
      classList: ['sent'],
      children: [
        makeNode({ classList: ['en'], tagName: 'BDI', children: [beforeText] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [startText] }),
        makeNode({ classList: ['gloss'], children: [aidText] }),
        makeNode({ classList: ['es'], tagName: 'BDI', children: [endText] }),
        makeNode({ classList: ['en'], tagName: 'BDI', children: [afterText] }),
      ],
    });
    const fallbackBoundsSel = {
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: container,
        startContainer: startText,
        startOffset: 4,
        endContainer: endText,
        endOffset: 5,
      }),
    };
    assert.deepEqual(extractSelectionBilingual(fallbackBoundsSel, { pair: EN_ES_PAIR }), {
      text: 'hola mundo',
      runs: [{ role: 'target', text: 'hola mundo' }],
    });

    // Throwing intersectsNode skips failing nodes without aborting the range
    const throwingIntersectsSel = {
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: container,
        startContainer: container,
        startOffset: 0,
        endContainer: container,
        endOffset: container.childNodes.length,
        intersectsNode(node) {
          if (node === beforeText) throw new Error('detached node');
          return node === startText;
        },
      }),
    };
    assert.deepEqual(extractSelectionBilingual(throwingIntersectsSel, { pair: EN_ES_PAIR }), {
      text: 'say hola',
      runs: [{ role: 'target', text: 'say hola' }],
    });

    // Throwing getRangeAt falls back to extractSelectionPlainText(selection)
    const throwingRangeSel = {
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt() {
        throw new Error('range unavailable');
      },
      toString: () => '  fallback   text  ',
    };
    assert.deepEqual(extractSelectionBilingual(throwingRangeSel, { pair: EN_ES_PAIR }), {
      text: 'fallback text',
      runs: [],
    });
  });
});
