export function createFrameScheduler(renderFn) {
  let pendingId = null;
  let usingRaf = false;

  const schedule = () => {
    if (pendingId !== null) return;
    const run = () => { pendingId = null; usingRaf = false; renderFn(); };
    if (typeof requestAnimationFrame === 'function') {
      usingRaf = true;
      pendingId = requestAnimationFrame(run);
    } else {
      usingRaf = false;
      pendingId = setTimeout(run, 16);
    }
  };

  const cancel = () => {
    if (pendingId === null) return;
    const id = pendingId;
    const wasRaf = usingRaf;
    pendingId = null;
    usingRaf = false;
    if (wasRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(id);
    else clearTimeout(id);
  };

  return { schedule, cancel };
}

export function parseSseFrame(rawFrame) {
  let eventName = 'message';
  const dataLines = [];
  for (const line of rawFrame.split('\n')) {
    if (!line || line.startsWith(':')) continue;
    if (line.startsWith('event:')) {
      eventName = line.slice(6).trim() || 'message';
    } else if (line.startsWith('data:')) {
      const value = line.slice(5);
      dataLines.push(value.startsWith(' ') ? value.slice(1) : value);
    }
  }
  if (!dataLines.length) return null;
  const rawData = dataLines.join('\n');
  let payload;
  try {
    payload = JSON.parse(rawData);
  } catch {
    payload = { text: rawData };
  }
  return { event: eventName, payload };
}

async function parseErrorResponse(res) {
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  const detail = (data && (data.detail || data.error)) || `HTTP ${res.status}`;
  const error = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  error.status = res.status;
  error.data = data;
  const bodyRequestId = data && typeof data.request_id === 'string' ? data.request_id.trim() : '';
  const headerRequestId = typeof res.headers?.get === 'function'
    ? String(res.headers.get('X-Request-ID') || '').trim()
    : '';
  const requestId = bodyRequestId || headerRequestId;
  if (requestId) error.requestId = requestId;
  return error;
}

async function readNonSseFallback(res, { onDelta, onDone }) {
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { text }; }
  const fallbackText = data.explanation ?? data.translation ?? data.text ?? '';
  if (fallbackText && onDelta) onDelta(String(fallbackText), data);
  if (onDone) onDone(data);
  return data;
}

function dispatchSseFrame(rawFrame, { onDelta, onDone, onError }, state) {
  const parsed = parseSseFrame(rawFrame);
  if (!parsed) return;
  if (parsed.event === 'delta') {
    const chunk = parsed.payload && typeof parsed.payload === 'object'
      ? (parsed.payload.text ?? parsed.payload.delta ?? '')
      : String(parsed.payload ?? '');
    if (chunk && onDelta) onDelta(String(chunk), parsed.payload);
    return;
  }
  if (parsed.event === 'done') {
    state.donePayload = parsed.payload;
    if (onDone) onDone(parsed.payload);
    return;
  }
  if (parsed.event === 'error') {
    const payload = parsed.payload && typeof parsed.payload === 'object' ? parsed.payload : null;
    const msg = (payload && (payload.detail || payload.error)) || 'Stream failed';
    const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    if (payload) err.data = payload;
    const payloadRequestId = payload && typeof payload.request_id === 'string'
      ? payload.request_id.trim()
      : '';
    const requestId = payloadRequestId || state.requestId || '';
    if (requestId) err.requestId = requestId;
    if (onError) onError(err);
    throw err;
  }
}

export async function streamSse(url, body, { signal, onDelta, onDone, onError } = {}) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Diglota-Request': '1',
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!res.ok) {
    const err = await parseErrorResponse(res);
    if (onError) onError(err);
    throw err;
  }

  const contentType = (res.headers && res.headers.get && res.headers.get('content-type')) || '';
  if (!contentType.includes('text/event-stream') || !res.body || typeof res.body.getReader !== 'function') {
    return readNonSseFallback(res, { onDelta, onDone });
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  const responseRequestId = typeof res.headers?.get === 'function'
    ? String(res.headers.get('X-Request-ID') || '').trim()
    : '';
  const state = { donePayload: null, requestId: responseRequestId };
  const handlers = { onDelta, onDone, onError };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
      let sep;
      while ((sep = buffer.indexOf('\n\n')) !== -1) {
        const frame = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        dispatchSseFrame(frame, handlers, state);
      }
    }
    buffer += decoder.decode().replace(/\r\n/g, '\n');
    if (buffer.trim()) dispatchSseFrame(buffer, handlers, state);
  } finally {
    try { reader.releaseLock(); } catch {}
  }

  return state.donePayload;
}
