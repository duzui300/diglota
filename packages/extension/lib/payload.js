export const MAX_TITLE_CHARS = 400;
export const MAX_URL_CHARS = 2048;
export const MAX_TEXT_CHARS = 480000;

export function capTitleHint(raw) {
  const trimmed = String(raw || '').trim();
  return trimmed ? trimmed.slice(0, MAX_TITLE_CHARS) : null;
}

export function capSourceUrl(raw) {
  const trimmed = String(raw || '').trim();
  if (!/^https?:\/\//i.test(trimmed)) return null;
  if (trimmed.length <= MAX_URL_CHARS) return trimmed;
  try {
    const parsed = new URL(trimmed);
    if (!parsed.origin || parsed.origin === 'null') return null;
    const stripped = `${parsed.origin}${parsed.pathname}`;
    return stripped.length <= MAX_URL_CHARS ? stripped : null;
  } catch {
    return null;
  }
}

export function capText(raw) {
  const trimmed = String(raw || '').trim();
  return trimmed ? trimmed.slice(0, MAX_TEXT_CHARS) : null;
}
