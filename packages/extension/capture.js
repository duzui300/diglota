/* Classic content script injected via chrome.scripting.executeScript.
 * Must stay non-module (no ESM export/import syntax) so MV3 executeScript
 * evaluates it cleanly and returns the final expression value. */
(function initDiglotaCapture(globalScope) {
  'use strict';

  const MAX_HTML_BYTES = Math.floor(3.8 * 1024 * 1024);
  const MAX_FALLBACK_CHARS = 450000;
  const MAX_TITLE_CHARS = 400;
  const MAX_URL_CHARS = 2048;
  const MAX_SELECTION_CHARS = 480000;
  const MIN_SELECTION_CHARS = 25;
  const SPARSE_BODY_TEXT_CHARS = 400;
  const SENSITIVE_META_RE = /(?:csrf|xsrf|authenticity|token|nonce|secret|session)/i;

  const UNSUPPORTED_PROTOCOLS = new Set([
    'chrome:',
    'edge:',
    'about:',
    'chrome-extension:',
    'moz-extension:',
    'devtools:',
    'view-source:',
    'chrome-search:',
    'brave:',
    'opera:',
    'vivaldi:',
  ]);

  const STRIP_TAGS = new Set([
    'style',
    'noscript',
    'svg',
    'canvas',
    'iframe',
    'object',
    'embed',
    'template',
  ]);

  const FORM_VALUE_TAGS = new Set(['input', 'textarea', 'select', 'option']);
  const URL_ATTRS = new Set(['src', 'srcset', 'href', 'poster']);

  const UTF8_ENCODER = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;

  function utf8ByteLength(text) {
    const value = String(text || '');
    if (UTF8_ENCODER) {
      return UTF8_ENCODER.encode(value).length;
    }
    return value.length;
  }

  function isJsonLdScript(el) {
    const type = String((el && el.getAttribute && el.getAttribute('type')) || '').split(';')[0].trim().toLowerCase();
    return type === 'application/ld+json';
  }

  function isCanonicalLink(el) {
    const rel = String((el && el.getAttribute && el.getAttribute('rel')) || '').toLowerCase().split(/\s+/);
    return rel.includes('canonical');
  }

  function isSensitiveMeta(el) {
    if (!el || typeof el.getAttribute !== 'function') return false;
    const attrs = ['name', 'property', 'http-equiv'];
    for (let i = 0; i < attrs.length; i += 1) {
      const value = el.getAttribute(attrs[i]);
      if (value && SENSITIVE_META_RE.test(String(value))) {
        return true;
      }
    }
    return false;
  }

  function normalizeCapturedUrl(rawHref) {
    const href = String(rawHref || '').trim();
    if (!href) return '';
    if (href.length <= MAX_URL_CHARS) return href;
    try {
      const parsed = new URL(href);
      if (!parsed.origin || parsed.origin === 'null') return '';
      const stripped = `${parsed.origin}${parsed.pathname}`;
      return stripped.length <= MAX_URL_CHARS ? stripped : '';
    } catch {
      return '';
    }
  }

  function selectLargestPrimaryContainer(doc) {
    let candidates = [];
    if (doc && typeof doc.querySelectorAll === 'function') {
      candidates = Array.from(doc.querySelectorAll('article, main, [role="main"]') || []);
    } else if (doc && typeof doc.querySelector === 'function') {
      const first = doc.querySelector('article, main, [role="main"]');
      if (first) candidates = [first];
    }
    let best = null;
    let bestLen = -1;
    for (let i = 0; i < candidates.length; i += 1) {
      const el = candidates[i];
      if (!el) continue;
      const textLen = String(el.innerText || el.textContent || '').trim().length;
      if (textLen > bestLen) {
        best = el;
        bestLen = textLen;
      }
    }
    return best;
  }

  function isElementHidden(el, win) {
    if (!el) return false;
    if (el.hidden) return true;
    const ariaHidden = el.getAttribute ? el.getAttribute('aria-hidden') : null;
    if (ariaHidden === 'true') return true;
    const inlineStyle = el.style;
    if (inlineStyle && (inlineStyle.display === 'none' || inlineStyle.visibility === 'hidden')) {
      return true;
    }
    if (win && typeof win.getComputedStyle === 'function') {
      try {
        const style = win.getComputedStyle(el);
        if (style && (style.display === 'none' || style.visibility === 'hidden')) {
          return true;
        }
      } catch {
        // Detached or synthetic elements may throw in getComputedStyle.
      }
    }
    return false;
  }

  function copySafeAttributes(liveEl, cloneEl, tag) {
    const attrs = liveEl.attributes;
    if (!attrs) return;
    for (let i = 0; i < attrs.length; i += 1) {
      const attr = attrs[i];
      if (!attr || !attr.name) continue;
      const name = String(attr.name).toLowerCase();
      const value = String(attr.value ?? '');
      if (name.startsWith('on')) continue;
      if (FORM_VALUE_TAGS.has(tag) && (name === 'value' || name === 'checked' || name === 'selected')) {
        continue;
      }
      if (URL_ATTRS.has(name)) {
        const trimmed = value.trim().toLowerCase();
        if (trimmed.startsWith('data:') || trimmed.startsWith('javascript:')) continue;
        if (name === 'srcset' && /(^|,\s*)data:/i.test(value)) continue;
      }
      try {
        cloneEl.setAttribute(attr.name, value);
      } catch {
        // Ignore malformed attribute names from exotic pages.
      }
    }
  }

  function appendSanitizedChildren(targetClone, nodes, doc, win, state) {
    for (let i = 0; i < nodes.length; i += 1) {
      const node = nodes[i];
      if (
        node
        && node.nodeType === 1
        && String(node.tagName || '').toLowerCase() === 'slot'
        && state.inShadow
        && typeof node.assignedNodes === 'function'
      ) {
        let assigned = [];
        try {
          assigned = Array.from(node.assignedNodes({ flatten: true }) || []);
        } catch {
          assigned = [];
        }
        if (assigned.length > 0) {
          appendSanitizedChildren(targetClone, assigned, doc, win, {
            ...state,
            inShadow: false,
          });
          continue;
        }
      }
      const childClone = cloneSanitizedNode(node, doc, win, state);
      if (childClone) {
        targetClone.appendChild(childClone);
      }
    }
  }

  function cloneSanitizedNode(liveNode, doc, win, state) {
    if (!liveNode) return null;
    if (liveNode.nodeType === 3) {
      return doc.createTextNode(liveNode.nodeValue || '');
    }
    if (liveNode.nodeType !== 1) {
      return null;
    }

    const tag = String(liveNode.tagName || '').toLowerCase();
    if (!tag) return null;

    if (state.inHead) {
      if (tag === 'title') {
        const clone = doc.createElement(tag);
        copySafeAttributes(liveNode, clone, tag);
        clone.textContent = liveNode.textContent || '';
        return clone;
      }
      if (tag === 'meta') {
        if (isSensitiveMeta(liveNode)) return null;
        const clone = doc.createElement(tag);
        copySafeAttributes(liveNode, clone, tag);
        return clone;
      }
      if (tag === 'link' && isCanonicalLink(liveNode)) {
        const clone = doc.createElement(tag);
        copySafeAttributes(liveNode, clone, tag);
        return clone;
      }
      if (tag === 'script' && isJsonLdScript(liveNode)) {
        const clone = doc.createElement('script');
        clone.setAttribute('type', 'application/ld+json');
        clone.textContent = liveNode.textContent || '';
        return clone;
      }
      return null;
    }

    if (tag === 'meta' && isSensitiveMeta(liveNode)) {
      return null;
    }

    if (tag === 'script') {
      if (!isJsonLdScript(liveNode)) return null;
      const clone = doc.createElement('script');
      clone.setAttribute('type', 'application/ld+json');
      clone.textContent = liveNode.textContent || '';
      return clone;
    }

    if (STRIP_TAGS.has(tag)) {
      return null;
    }

    if (tag !== 'html' && tag !== 'body' && tag !== 'head' && isElementHidden(liveNode, win)) {
      const stub = doc.createElement(tag);
      stub.setAttribute('data-diglota-hidden', '1');
      return stub;
    }

    const clone = doc.createElement(tag);
    copySafeAttributes(liveNode, clone, tag);

    // Never leak user-entered form values or CSRF tokens from logged-in pages.
    if (tag === 'input') {
      if ('value' in clone) clone.value = '';
      return clone;
    }
    if (tag === 'textarea' || tag === 'select') {
      return clone;
    }

    const entersMain = state.inMain
      || tag === 'article'
      || tag === 'main'
      || String((liveNode.getAttribute && liveNode.getAttribute('role')) || '').toLowerCase() === 'main';

    let shouldFlattenShadow = false;
    if (liveNode.shadowRoot) {
      if (entersMain) {
        shouldFlattenShadow = true;
      } else if (tag.includes('-')) {
        const flattenCustom = typeof state.shouldFlattenCustomShadows === 'function'
          ? state.shouldFlattenCustomShadows()
          : Boolean(state.flattenCustomShadows);
        shouldFlattenShadow = flattenCustom;
      }
    }

    const childState = {
      inHead: tag === 'head',
      inMain: entersMain,
      flattenCustomShadows: state.flattenCustomShadows,
      shouldFlattenCustomShadows: state.shouldFlattenCustomShadows,
      inShadow: shouldFlattenShadow || state.inShadow,
    };

    const sourceChildren = shouldFlattenShadow
      ? (liveNode.shadowRoot.childNodes || [])
      : (liveNode.childNodes || []);

    appendSanitizedChildren(clone, sourceChildren, doc, win, childState);
    return clone;
  }

  function serializeDocumentForDiglota(doc, win) {
    function stripRubyAnnotations(root) {
      if (!root) return;
      if (typeof root.querySelectorAll === 'function') {
        const nodes = root.querySelectorAll('rt, rp');
        for (let i = 0; i < nodes.length; i += 1) {
          const el = nodes[i];
          if (el && typeof el.remove === 'function') {
            el.remove();
          } else if (el && el.parentNode && typeof el.parentNode.removeChild === 'function') {
            el.parentNode.removeChild(el);
          }
        }
        return;
      }
      if (Array.isArray(root.childNodes)) {
        for (let i = root.childNodes.length - 1; i >= 0; i -= 1) {
          const child = root.childNodes[i];
          const tag = child && child.nodeType === 1 ? String(child.tagName || '').toLowerCase() : '';
          if (tag === 'rt' || tag === 'rp') {
            root.childNodes.splice(i, 1);
          } else if (child && child.nodeType === 1) {
            stripRubyAnnotations(child);
          }
        }
      }
    }

    function extractTextWithoutRuby(node) {
      if (!node) return '';
      if (typeof node.cloneNode === 'function') {
        try {
          const clone = node.cloneNode(true);
          if (clone) {
            stripRubyAnnotations(clone);
            return String(clone.innerText || clone.textContent || '').trim();
          }
        } catch {
          // Fall back to direct text extraction when cloning fails.
        }
      }
      return String(node.innerText || node.textContent || '').trim();
    }

    let cachedBodyText = null;
    function getBodyText() {
      if (cachedBodyText === null) {
        cachedBodyText = extractTextWithoutRuby(doc.body);
      }
      return cachedBodyText;
    }

    const baseState = {
      inHead: false,
      inMain: false,
      flattenCustomShadows: false,
      shouldFlattenCustomShadows: () => getBodyText().length < SPARSE_BODY_TEXT_CHARS,
      inShadow: false,
    };

    const rootEl = doc.documentElement;
    let html = '';
    let truncated = false;
    let fallbackText = '';

    if (rootEl) {
      const clonedRoot = cloneSanitizedNode(rootEl, doc, win, baseState);
      if (clonedRoot) {
        html = `<!DOCTYPE html>${clonedRoot.outerHTML}`;
      }
    }

    if (utf8ByteLength(html) > MAX_HTML_BYTES) {
      const primary = selectLargestPrimaryContainer(doc);
      if (primary) {
        const clonedHead = doc.head
          ? cloneSanitizedNode(doc.head, doc, win, {
            inHead: false,
            inMain: false,
            flattenCustomShadows: false,
            inShadow: false,
          })
          : null;
        const clonedMain = cloneSanitizedNode(primary, doc, win, {
          inHead: false,
          inMain: true,
          flattenCustomShadows: true,
          inShadow: false,
        });
        const headMarkup = clonedHead ? clonedHead.outerHTML : '';
        const mainMarkup = clonedMain ? clonedMain.outerHTML : '';
        html = `<!DOCTYPE html><html>${headMarkup}<body>${mainMarkup}</body></html>`;
        truncated = true;
      }
    }

    if (utf8ByteLength(html) > MAX_HTML_BYTES) {
      html = '';
      truncated = true;
      fallbackText = getBodyText().slice(0, MAX_FALLBACK_CHARS);
    }

    return { html, fallbackText, truncated };
  }

  function captureCurrentPage(doc, win) {
    const targetDoc = doc || (typeof document !== 'undefined' ? document : null);
    const targetWin = win || (typeof window !== 'undefined' ? window : null);
    if (!targetDoc || !targetWin) {
      return { ok: false, code: 'no_document', reason: 'No active document available to capture.' };
    }

    const href = String((targetWin.location && targetWin.location.href) || '');
    const protocol = String((targetWin.location && targetWin.location.protocol) || '').toLowerCase();
    if (UNSUPPORTED_PROTOCOLS.has(protocol)) {
      return {
        ok: false,
        code: 'unsupported_page',
        reason: 'Browser internal pages cannot be captured. Open a regular webpage first.',
      };
    }

    const contentType = String(targetDoc.contentType || '').toLowerCase();
    if (contentType === 'application/pdf') {
      return {
        ok: false,
        code: 'unsupported_pdf',
        reason: 'PDF viewer tabs cannot be clipped directly. Download the text or paste it in Diglota.',
      };
    }

    function stripSelectionRuby(root) {
      if (!root) return;
      if (typeof root.querySelectorAll === 'function') {
        const nodes = root.querySelectorAll('rt, rp');
        for (let i = 0; i < nodes.length; i += 1) {
          const el = nodes[i];
          if (el && typeof el.remove === 'function') {
            el.remove();
          } else if (el && el.parentNode && typeof el.parentNode.removeChild === 'function') {
            el.parentNode.removeChild(el);
          }
        }
        return;
      }
      if (Array.isArray(root.childNodes)) {
        for (let i = root.childNodes.length - 1; i >= 0; i -= 1) {
          const child = root.childNodes[i];
          const tag = child && child.nodeType === 1 ? String(child.tagName || '').toLowerCase() : '';
          if (tag === 'rt' || tag === 'rp') {
            root.childNodes.splice(i, 1);
          } else if (child && child.nodeType === 1) {
            stripSelectionRuby(child);
          }
        }
      }
    }

    function extractSelectionText(sel, docRef) {
      if (!sel) return '';
      if (
        typeof sel.rangeCount === 'number'
        && sel.rangeCount > 0
        && typeof sel.getRangeAt === 'function'
        && docRef
        && typeof docRef.createElement === 'function'
      ) {
        try {
          const container = docRef.createElement('div');
          for (let i = 0; i < sel.rangeCount; i += 1) {
            const range = sel.getRangeAt(i);
            if (range && typeof range.cloneContents === 'function') {
              container.appendChild(range.cloneContents());
            }
          }
          stripSelectionRuby(container);
          return String(container.innerText || container.textContent || '').trim();
        } catch {
          // Fall through to sel.toString()
        }
      }
      return String(sel.toString ? sel.toString() : sel).trim();
    }

    let selectionText = '';
    let selectionCharCount = 0;
    try {
      const sel = typeof targetWin.getSelection === 'function' ? targetWin.getSelection() : null;
      const text = extractSelectionText(sel, targetDoc);
      selectionCharCount = text.length;
      if (text.length >= MIN_SELECTION_CHARS) {
        selectionText = text.slice(0, MAX_SELECTION_CHARS);
      }
    } catch {
      selectionText = '';
      selectionCharCount = 0;
    }

    const serialized = serializeDocumentForDiglota(targetDoc, targetWin);
    return {
      ok: true,
      url: normalizeCapturedUrl(href),
      title: String(targetDoc.title || '').trim().slice(0, MAX_TITLE_CHARS),
      html: serialized.html,
      selectionText,
      selectionCharCount,
      fallbackText: serialized.fallbackText,
      truncated: serialized.truncated,
    };
  }

  globalScope.__diglotaSerializeDocument = serializeDocumentForDiglota;
  globalScope.__diglotaCapture = captureCurrentPage;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { serializeDocumentForDiglota, captureCurrentPage };
  }

  if (typeof document !== 'undefined' && typeof window !== 'undefined') {
    return captureCurrentPage(document, window);
  }
  return { serializeDocumentForDiglota, captureCurrentPage };
})(typeof globalThis !== 'undefined' ? globalThis : this);
