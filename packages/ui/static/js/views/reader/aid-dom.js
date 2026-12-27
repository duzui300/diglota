import { escapeHtml } from '../../lib/dom.js';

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
