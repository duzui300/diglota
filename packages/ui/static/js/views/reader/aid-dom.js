import { escapeHtml } from '../../lib/dom.js';

const KANA_CHAR_RE = /^[\u3040-\u309f\u30a0-\u30ffー]$/;

export function splitTrailingOkurigana(baseText, aidText) {
  const base = String(baseText ?? '');
  const aid = String(aidText ?? '');
  let baseEnd = base.length;
  let aidEnd = aid.length;
  while (
    baseEnd > 1
    && aidEnd > 1
    && base[baseEnd - 1] === aid[aidEnd - 1]
    && KANA_CHAR_RE.test(base[baseEnd - 1])
  ) {
    baseEnd -= 1;
    aidEnd -= 1;
  }
  return {
    rubyBase: base.slice(0, baseEnd),
    rubyAid: aid.slice(0, aidEnd),
    trailingKana: base.slice(baseEnd),
  };
}

export function buildRubyHtml(baseText, aidText, aidKind, attrs = '') {
  const escapedAidKind = escapeHtml(aidKind || 'ruby');
  return `<ruby class="aid-${escapedAidKind}"${attrs}>${escapeHtml(baseText)}<rp>(</rp><rt class="reading-aid">${escapeHtml(aidText)}</rt><rp>)</rp></ruby>`;
}

export function createRubyElement(baseText, aidText, aidKind, doc = typeof document !== 'undefined' ? document : null) {
  if (!doc || typeof doc.createElement !== 'function') return null;
  const ruby = doc.createElement('ruby');
  ruby.className = `aid-${aidKind || 'ruby'}`;
  const baseNode = typeof doc.createTextNode === 'function'
    ? doc.createTextNode(String(baseText ?? ''))
    : null;
  const rpOpen = doc.createElement('rp');
  rpOpen.textContent = '(';
  const rt = doc.createElement('rt');
  rt.className = 'reading-aid';
  rt.textContent = String(aidText ?? '');
  const rpClose = doc.createElement('rp');
  rpClose.textContent = ')';
  if (typeof ruby.appendChild === 'function') {
    if (baseNode) {
      ruby.appendChild(baseNode);
    } else {
      ruby.textContent = String(baseText ?? '');
    }
    ruby.appendChild(rpOpen);
    ruby.appendChild(rt);
    ruby.appendChild(rpClose);
  }
  return ruby;
}

export function hasExistingRubyChild(el) {
  if (!el) return false;
  if (typeof el.querySelector === 'function' && el.querySelector('ruby')) return true;
  const children = el.children || el.childNodes;
  if (children && typeof children[Symbol.iterator] === 'function') {
    for (const child of children) {
      if (String(child?.tagName || '').toUpperCase() === 'RUBY') return true;
    }
  }
  return false;
}
