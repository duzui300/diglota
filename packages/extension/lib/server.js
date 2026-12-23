/**
 * Local Diglota server validation, probing, and discovery.
 */

export const DEFAULT_CANDIDATE_URLS = [
  'http://127.0.0.1:8787',
  'http://127.0.0.1:18787',
  'http://127.0.0.1:18788',
  'http://127.0.0.1:18789',
  'http://127.0.0.1:18790',
  'http://127.0.0.1:18791',
];

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost']);

export function normalizeServerUrl(raw) {
  const trimmed = String(raw || '').trim();
  if (!trimmed) return null;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.protocol !== 'http:') return null;
  if (parsed.username || parsed.password) return null;
  if (parsed.search || parsed.hash) return null;
  const host = (parsed.hostname || '').toLowerCase();
  if (!LOOPBACK_HOSTS.has(host)) return null;
  const pathname = parsed.pathname === '/' ? '' : parsed.pathname.replace(/\/+$/, '');
  return `${parsed.origin}${pathname}`;
}

export async function probeServer(baseUrl, { timeoutMs = 800, fetchImpl, signal } = {}) {
  const normalized = normalizeServerUrl(baseUrl);
  if (!normalized) {
    return { ok: false, baseUrl: null, error: 'Server URL must be a local http://127.0.0.1 or http://localhost address.' };
  }
  if (signal && signal.aborted) {
    return { ok: false, baseUrl: normalized, error: 'Aborted' };
  }
  const fetchFn = fetchImpl || fetch;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const onExternalAbort = controller && signal ? () => controller.abort() : null;
  if (onExternalAbort) {
    signal.addEventListener('abort', onExternalAbort, { once: true });
  }
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const response = await fetchFn(`${normalized}/api/status`, {
      method: 'GET',
      headers: { 'X-Diglota-Request': '1' },
      signal: controller ? controller.signal : undefined,
    });
    if (!response.ok) {
      if (response.status === 403) {
        let detail = '';
        try {
          const payload = await response.json();
          detail = String(payload?.detail || payload?.error || '');
        } catch {
          // Ignore non-JSON 403 bodies.
        }
        if (detail.toLowerCase().includes('extension origin refused')) {
          const extra = detail.replace(/^extension origin refused[:.\s-]*/i, '').trim();
          return {
            ok: false,
            code: 'origin_refused',
            baseUrl: normalized,
            httpStatus: 403,
            detail,
            error: extra
              ? `Diglota refused this extension origin. ${extra}`
              : 'Diglota refused this extension origin. Add your extension ID to DIGLOT_ALLOWED_EXTENSION_IDS.',
          };
        }
      }
      return { ok: false, baseUrl: normalized, httpStatus: response.status, error: `HTTP ${response.status}` };
    }
    const data = await response.json();
    if (!data || data.app !== 'diglota') {
      return { ok: false, baseUrl: normalized, error: 'Endpoint is not a Diglota server.' };
    }
    return { ok: true, baseUrl: normalized, status: data };
  } catch (err) {
    const error = err && err.name === 'AbortError'
      ? (signal && signal.aborted ? 'Aborted' : 'Timed out')
      : String(err?.message || err);
    return { ok: false, baseUrl: normalized, error };
  } finally {
    if (timer) clearTimeout(timer);
    if (onExternalAbort && signal) {
      signal.removeEventListener('abort', onExternalAbort);
    }
  }
}

export async function discoverServer({ savedUrl = '', lastBaseUrl = '', timeoutMs = 800, fetchImpl } = {}) {
  let refused = null;
  const normalizedSaved = normalizeServerUrl(savedUrl);
  if (normalizedSaved) {
    return probeServer(normalizedSaved, { timeoutMs, fetchImpl });
  }

  const normalizedLast = normalizeServerUrl(lastBaseUrl);
  if (normalizedLast && normalizedLast !== normalizedSaved) {
    const lastResult = await probeServer(normalizedLast, { timeoutMs, fetchImpl });
    if (lastResult.ok) return lastResult;
    if (lastResult.code === 'origin_refused' && !refused) refused = lastResult;
  }

  const candidates = DEFAULT_CANDIDATE_URLS.filter(
    (url) => url !== normalizedSaved && url !== normalizedLast,
  );
  let results = [];
  if (candidates.length > 0) {
    const fallbackController = typeof AbortController !== 'undefined' ? new AbortController() : null;
    results = new Array(candidates.length);
    const winner = await new Promise((resolve) => {
      let settled = false;
      let remaining = candidates.length;
      candidates.forEach((url, idx) => {
        probeServer(url, {
          timeoutMs,
          fetchImpl,
          signal: fallbackController ? fallbackController.signal : undefined,
        })
          .catch(() => ({ ok: false, baseUrl: url, error: 'Probe failed' }))
          .then((result) => {
            results[idx] = result;
            if (!settled && result && result.ok) {
              settled = true;
              if (fallbackController) {
                try { fallbackController.abort(); } catch {}
              }
              resolve(result);
              return;
            }
            remaining -= 1;
            if (!settled && remaining === 0) {
              settled = true;
              resolve(null);
            }
          });
      });
    });
    if (winner) return winner;
  }

  const candidateRefused = results.find((item) => item && item.code === 'origin_refused');
  if (refused || candidateRefused) {
    return refused || candidateRefused;
  }

  return {
    ok: false,
    baseUrl: null,
    status: null,
    error: 'Diglota is not running on this machine.',
  };
}
