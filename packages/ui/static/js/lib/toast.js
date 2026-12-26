/**
 * Transient toast notification helper backed by ARIA live-region announcements.
 */

import { $, announce } from './dom.js';

export function toast(message, kind = '') {
  announce(message, { politeness: kind === 'err' ? 'assertive' : 'polite' });
  const container = $('#toasts');
  if (!container) return;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.append(el);
  setTimeout(() => {
    el.remove();
  }, kind === 'err' ? 5200 : 2600);
}
