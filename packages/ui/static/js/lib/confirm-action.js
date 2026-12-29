/**
 * Two-step destructive confirmation helper for UI action buttons.
 */

import { announce, isImeComposing } from './dom.js';

/**
 * Bind a two-step destructive confirmation to a button without an auto-disarm timer.
 * First activation arms the button, updates its label/aria-label, and announces the prompt.
 * Pressing Escape, clicking outside the button, or calling destroy() disarms it cleanly.
 */
export function bindConfirmAction(button, {
  confirmText,
  confirmAriaLabel = '',
  confirmTitle = '',
  announceMessage = '',
  onConfirm,
  stopPropagation = false,
} = {}) {
  if (!button || typeof button.addEventListener !== 'function') {
    return { disarm: () => {}, destroy: () => {} };
  }
  const defaults = {
    text: button.textContent || '',
    ariaLabel: typeof button.getAttribute === 'function' ? button.getAttribute('aria-label') : null,
    title: button.title || '',
  };
  let docBound = false;

  const unbindDoc = () => {
    if (!docBound || typeof document === 'undefined' || typeof document.removeEventListener !== 'function') return;
    docBound = false;
    document.removeEventListener('keydown', onDocKeydown, true);
    document.removeEventListener('click', onDocClick, true);
  };

  const disarm = () => {
    unbindDoc();
    if (button.dataset) button.dataset.armed = '0';
    if (button.classList) button.classList.remove('danger');
    button.textContent = defaults.text;
    if (defaults.ariaLabel !== null && typeof button.setAttribute === 'function') {
      button.setAttribute('aria-label', defaults.ariaLabel);
    } else if (defaults.ariaLabel === null && typeof button.removeAttribute === 'function') {
      button.removeAttribute('aria-label');
    }
    button.title = defaults.title;
  };

  const onDocKeydown = (event) => {
    if (isImeComposing(event) || event.key !== 'Escape') return;
    if (button.isConnected === false || button.dataset?.armed !== '1') {
      unbindDoc();
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    disarm();
  };

  const onDocClick = (event) => {
    if (button.isConnected === false || button.dataset?.armed !== '1') {
      unbindDoc();
      return;
    }
    const target = event.target;
    if (target === button || (typeof button.contains === 'function' && button.contains(target))) return;
    disarm();
  };

  const bindDoc = () => {
    if (docBound || typeof document === 'undefined' || typeof document.addEventListener !== 'function') return;
    docBound = true;
    document.addEventListener('keydown', onDocKeydown, true);
    document.addEventListener('click', onDocClick, true);
  };

  const onClick = async (event) => {
    if (stopPropagation && event && typeof event.stopPropagation === 'function') {
      event.stopPropagation();
    }
    if (button.dataset?.armed !== '1') {
      if (button.dataset) button.dataset.armed = '1';
      if (button.classList) button.classList.add('danger');
      if (confirmText) button.textContent = confirmText;
      const nextAria = typeof confirmAriaLabel === 'function' ? confirmAriaLabel() : confirmAriaLabel;
      if (nextAria && typeof button.setAttribute === 'function') {
        button.setAttribute('aria-label', nextAria);
      }
      if (confirmTitle) button.title = confirmTitle;
      const msg = typeof announceMessage === 'function'
        ? announceMessage()
        : (announceMessage || nextAria || confirmText);
      if (msg) announce(msg);
      bindDoc();
      return;
    }
    unbindDoc();
    if (typeof onConfirm === 'function') {
      await onConfirm(event, { disarm });
    }
  };

  button.addEventListener('click', onClick);

  return {
    disarm,
    destroy: () => {
      unbindDoc();
      if (typeof button.removeEventListener === 'function') {
        button.removeEventListener('click', onClick);
      }
    },
  };
}
