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
  const VOID_TAGS = new Set([
    'br',
    'img',
    'hr',
    'meta',
    'link',
    'input',
    'source',
    'area',
    'base',
    'col',
    'embed',
    'track',
    'wbr',
  ]);
  const SAFE_ATTR_NAME_RE = /^[^\s"'=<>`/\u0000-\u001f\u007f]+$/;

  function utf8ByteLength(text) {
    const value = String(text || '');
    let bytes = 0;
    for (let i = 0; i < value.length; i += 1) {
      const code = value.charCodeAt(i);
      if (code < 0x80) {
        bytes += 1;
      } else if (code < 0x800) {
        bytes += 2;
      } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < value.length) {
        const next = value.charCodeAt(i + 1);
        if (next >= 0xdc00 && next <= 0xdfff) {
          bytes += 4;
          i += 1;
        } else {
          bytes += 3;
        }
      } else {
        bytes += 3;
      }
    }
    return bytes;
  }

  function escapeHtmlText(text) {
    return String(text || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function escapeHtmlAttr(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;')
      .replace(/</g, '&lt;');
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
        stripRubyAnnotations(container);
        return String(container.innerText || container.textContent || '').trim();
      } catch {
        // Fall through to sel.toString()
      }
    }
    return String(sel.toString ? sel.toString() : sel).trim();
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
      const textLen = String(el.textContent || '').trim().length;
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
    if (typeof el.checkVisibility === 'function') {
      try {
        return !el.checkVisibility({ checkVisibilityCSS: true });
      } catch {
        // Fall through to getComputedStyle if checkVisibility throws on synthetic elements.
      }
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

  function isSafeAttribute(name, value, tag) {
    if (name.startsWith('on')) return false;
    if (FORM_VALUE_TAGS.has(tag) && (name === 'value' || name === 'checked' || name === 'selected')) {
      return false;
    }
    if (URL_ATTRS.has(name)) {
      const trimmed = value.trim().toLowerCase();
      if (trimmed.startsWith('data:') || trimmed.startsWith('javascript:')) return false;
      if (name === 'srcset' && /(^|,\s*)data:/i.test(value)) return false;
    }
    return true;
  }

  function serializeSafeAttributes(liveEl, tag) {
    const attrs = liveEl.attributes;
    if (!attrs || !attrs.length) return '';
    let out = '';
    for (let i = 0; i < attrs.length; i += 1) {
      const attr = attrs[i];
      if (!attr || !attr.name) continue;
      const rawName = String(attr.name);
      if (!SAFE_ATTR_NAME_RE.test(rawName)) continue;
      const name = rawName.toLowerCase();
      const value = String(attr.value ?? '');
      if (!isSafeAttribute(name, value, tag)) continue;
      out += ` ${rawName}="${escapeHtmlAttr(value)}"`;
    }
    return out;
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

  function cloneJsonLdScript(liveNode, doc) {
    if (!isJsonLdScript(liveNode)) return null;
    const clone = doc.createElement('script');
    clone.setAttribute('type', 'application/ld+json');
    clone.textContent = liveNode.textContent || '';
    return clone;
  }

  function cloneHeadNode(liveNode, tag, doc) {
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
    if (tag === 'script') {
      return cloneJsonLdScript(liveNode, doc);
    }
    return null;
  }

  function resolveShadowChildren(liveNode, tag, state) {
    const entersMain = state.inMain
      || tag === 'article'
      || tag === 'main'
      || String((liveNode.getAttribute && liveNode.getAttribute('role')) || '').toLowerCase() === 'main';

    let shouldFlattenShadow = false;
    if (liveNode.shadowRoot) {
      if (entersMain) {
        shouldFlattenShadow = true;
      } else if (tag.includes('-')) {
        shouldFlattenShadow = typeof state.shouldFlattenCustomShadows === 'function'
          ? state.shouldFlattenCustomShadows()
          : Boolean(state.flattenCustomShadows);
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

    return { sourceChildren, childState };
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

  function cloneBodyElement(liveNode, tag, doc, win, state) {
    if (tag === 'meta' && isSensitiveMeta(liveNode)) return null;
    if (tag === 'script') return cloneJsonLdScript(liveNode, doc);
    if (STRIP_TAGS.has(tag)) return null;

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

    const { sourceChildren, childState } = resolveShadowChildren(liveNode, tag, state);
    appendSanitizedChildren(clone, sourceChildren, doc, win, childState);
    return clone;
  }

  function cloneSanitizedNode(liveNode, doc, win, state) {
    if (!liveNode) return null;
    if (liveNode.nodeType === 3) {
      return doc.createTextNode(liveNode.nodeValue || '');
    }
    if (liveNode.nodeType !== 1) return null;

    const tag = String(liveNode.tagName || '').toLowerCase();
    if (!tag) return null;
    if (state.inHead) {
      return cloneHeadNode(liveNode, tag, doc);
    }
    return cloneBodyElement(liveNode, tag, doc, win, state);
  }

  function createStreamWriter(limit) {
    return { chunks: [], bytes: 0, limit, exceeded: false };
  }

  function pushChunk(out, str) {
    if (out.exceeded || !str) return;
    const len = utf8ByteLength(str);
    if (out.bytes + len > out.limit) {
      out.exceeded = true;
      return;
    }
    out.bytes += len;
    out.chunks.push(str);
  }

  function serializeHeadNode(liveNode, tag, out) {
    if (tag === 'title') {
      const attrs = serializeSafeAttributes(liveNode, tag);
      pushChunk(out, `<title${attrs}>${escapeHtmlText(liveNode.textContent || '')}</title>`);
      return;
    }
    if (tag === 'meta') {
      if (isSensitiveMeta(liveNode)) return;
      pushChunk(out, `<meta${serializeSafeAttributes(liveNode, tag)}>`);
      return;
    }
    if (tag === 'link' && isCanonicalLink(liveNode)) {
      pushChunk(out, `<link${serializeSafeAttributes(liveNode, tag)}>`);
      return;
    }
    if (tag === 'script' && isJsonLdScript(liveNode)) {
      pushChunk(out, `<script type="application/ld+json">${liveNode.textContent || ''}</script>`);
    }
  }

  function serializeChildren(nodes, out, win, state) {
    for (let i = 0; i < nodes.length; i += 1) {
      if (out.exceeded) return;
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
          serializeChildren(assigned, out, win, { ...state, inShadow: false });
          continue;
        }
      }
      serializeSanitizedNode(node, out, win, state);
    }
  }

  function serializeBodyElement(liveNode, tag, out, win, state) {
    if (tag === 'meta' && isSensitiveMeta(liveNode)) return;
    if (tag === 'script') {
      if (isJsonLdScript(liveNode)) {
        pushChunk(out, `<script type="application/ld+json">${liveNode.textContent || ''}</script>`);
      }
      return;
    }
    if (STRIP_TAGS.has(tag)) return;

    if (tag !== 'html' && tag !== 'body' && tag !== 'head' && isElementHidden(liveNode, win)) {
      pushChunk(out, VOID_TAGS.has(tag) ? `<${tag} data-diglota-hidden="1">` : `<${tag} data-diglota-hidden="1"></${tag}>`);
      return;
    }

    pushChunk(out, `<${tag}${serializeSafeAttributes(liveNode, tag)}>`);
    if (out.exceeded || VOID_TAGS.has(tag)) return;

    // Never leak user-entered form values or CSRF tokens from logged-in pages.
    if (tag === 'textarea' || tag === 'select') {
      pushChunk(out, `</${tag}>`);
      return;
    }

    const { sourceChildren, childState } = resolveShadowChildren(liveNode, tag, state);
    serializeChildren(sourceChildren, out, win, childState);
    if (!out.exceeded) {
      pushChunk(out, `</${tag}>`);
    }
  }

  function serializeSanitizedNode(liveNode, out, win, state) {
    if (!liveNode || out.exceeded) return;
    if (liveNode.nodeType === 3) {
      pushChunk(out, escapeHtmlText(liveNode.nodeValue || ''));
      return;
    }
    if (liveNode.nodeType !== 1) return;

    const tag = String(liveNode.tagName || '').toLowerCase();
    if (!tag) return;
    if (state.inHead) {
      serializeHeadNode(liveNode, tag, out);
      return;
    }
    serializeBodyElement(liveNode, tag, out, win, state);
  }

  function serializeDocumentForDiglota(doc, win) {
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
    if (rootEl) {
      const fullOut = createStreamWriter(MAX_HTML_BYTES);
      pushChunk(fullOut, '<!DOCTYPE html>');
      serializeSanitizedNode(rootEl, fullOut, win, baseState);
      if (!fullOut.exceeded) {
        return { html: fullOut.chunks.join(''), fallbackText: '', truncated: false };
      }

      const primary = selectLargestPrimaryContainer(doc);
      if (primary) {
        const primaryOut = createStreamWriter(MAX_HTML_BYTES);
        pushChunk(primaryOut, '<!DOCTYPE html><html>');
        if (doc.head) {
          serializeSanitizedNode(doc.head, primaryOut, win, {
            inHead: false,
            inMain: false,
            flattenCustomShadows: false,
            inShadow: false,
          });
        }
        pushChunk(primaryOut, '<body>');
        serializeSanitizedNode(primary, primaryOut, win, {
          inHead: false,
          inMain: true,
          flattenCustomShadows: true,
          inShadow: false,
        });
        pushChunk(primaryOut, '</body></html>');
        if (!primaryOut.exceeded) {
          return { html: primaryOut.chunks.join(''), fallbackText: '', truncated: true };
        }
      }

      return {
        html: '',
        fallbackText: getBodyText().slice(0, MAX_FALLBACK_CHARS),
        truncated: true,
      };
    }

    return { html: '', fallbackText: '', truncated: false };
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

  const exportedHelpers = {
    serializeDocumentForDiglota,
    captureCurrentPage,
    UNSUPPORTED_PROTOCOLS,
    cloneHeadNode,
    cloneJsonLdScript,
    cloneBodyElement,
    resolveShadowChildren,
    stripRubyAnnotations,
  };

  globalScope.__diglotaSerializeDocument = serializeDocumentForDiglota;
  globalScope.__diglotaCapture = captureCurrentPage;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = exportedHelpers;
  }

  if (typeof document !== 'undefined' && typeof window !== 'undefined') {
    return captureCurrentPage(document, window);
  }
  return exportedHelpers;
})(typeof globalThis !== 'undefined' ? globalThis : this);
