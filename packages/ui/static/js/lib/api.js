/**
 * Fetch wrapper and HTTP error detail formatting.
 */

function joinBaseUrl(baseUrl, path) {
  const base = String(baseUrl || '').trim().replace(/\/+$/, '');
  const target = String(path || '');
  if (!base || /^https?:\/\//i.test(target)) return target;
  return target.startsWith('/') ? `${base}${target}` : `${base}/${target}`;
}

function formatValidationItem(item) {
  if (typeof item === 'string') return item.trim();
  if (!item || typeof item !== 'object') return String(item ?? '').trim();
  const rawMsg = typeof item.msg === 'string' ? item.msg.trim() : '';
  const msg = rawMsg.replace(/^Value error,\s*/i, '');
  const loc = Array.isArray(item.loc)
    ? item.loc
        .filter((part, idx) => !(idx === 0 && ['body', 'query', 'path', 'header'].includes(String(part))))
        .map((part) => String(part))
        .filter(Boolean)
    : [];
  const field = loc.join('.');
  if (field && msg) return `${field}: ${msg}`;
  if (msg) return msg;
  if (field) return `${field}: invalid value`;
  return '';
}

export function formatErrorDetail(detail, status) {
  if (typeof detail === 'string') return detail || `HTTP ${status}`;
  if (Array.isArray(detail)) {
    const messages = [];
    for (const item of detail) {
      const formatted = formatValidationItem(item);
      if (formatted && !messages.includes(formatted)) messages.push(formatted);
    }
    return messages.length ? messages.join('; ') : `HTTP ${status}`;
  }
  if (detail && typeof detail === 'object') {
    if (typeof detail.detail === 'string' && detail.detail.trim()) return detail.detail.trim();
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message.trim();
    return JSON.stringify(detail);
  }
  return detail ? String(detail) : `HTTP ${status}`;
}

function attachErrorMetadata(error, response, data) {
  error.status = response.status;
  error.data = data;
  const bodyRequestId = data && typeof data.request_id === 'string' ? data.request_id.trim() : '';
  const headerRequestId = typeof response.headers?.get === 'function'
    ? String(response.headers.get('X-Request-ID') || '').trim()
    : '';
  const requestId = bodyRequestId || headerRequestId;
  if (requestId) error.requestId = requestId;
  return error;
}

export function createApiClient({ baseUrl = '', extraHeaders = {}, fetchImpl } = {}) {
  return async function request(path, options = {}) {
    const fetchFn = fetchImpl || fetch;
    const headers = {
      'Content-Type': 'application/json',
      'X-Diglota-Request': '1',
      ...extraHeaders,
      ...(options.headers || {}),
    };
    const response = await fetchFn(joinBaseUrl(baseUrl, path), {
      ...options,
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
    const text = await response.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!response.ok) {
      const detail = (data && (data.detail ?? data.error)) || `HTTP ${response.status}`;
      const error = new Error(formatErrorDetail(detail, response.status));
      throw attachErrorMetadata(error, response, data);
    }
    return data;
  };
}

export async function apiBlob(path, options = {}) {
  const { fetchImpl, baseUrl = '', extraHeaders = {}, ...fetchOptions } = options;
  const fetchFn = fetchImpl || fetch;
  const headers = {
    'X-Diglota-Request': '1',
    ...extraHeaders,
    ...(fetchOptions.headers || {}),
  };
  const init = { ...fetchOptions, headers };
  if (
    fetchOptions.body !== undefined
    && typeof fetchOptions.body !== 'string'
    && !(typeof FormData !== 'undefined' && fetchOptions.body instanceof FormData)
    && !(typeof Blob !== 'undefined' && fetchOptions.body instanceof Blob)
  ) {
    if (!headers['Content-Type'] && !headers['content-type']) {
      headers['Content-Type'] = 'application/json';
    }
    init.body = JSON.stringify(fetchOptions.body);
  }
  const response = await fetchFn(joinBaseUrl(baseUrl, path), init);
  if (!response.ok) {
    let data = null;
    if (typeof response.text === 'function') {
      const text = await response.text();
      try { data = text ? JSON.parse(text) : null; } catch { data = text ? { detail: text } : null; }
    } else if (typeof response.json === 'function') {
      try { data = await response.json(); } catch { data = null; }
    }
    const detail = (data && (data.detail ?? data.error)) || response.statusText || `HTTP ${response.status}`;
    const error = new Error(formatErrorDetail(detail, response.status));
    throw attachErrorMetadata(error, response, data);
  }
  const blob = await response.blob();
  return { blob, headers: response.headers, status: response.status, response };
}

export const api = createApiClient();
