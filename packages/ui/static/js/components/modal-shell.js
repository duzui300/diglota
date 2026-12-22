import { $ } from '../lib/dom.js';
import {
  focusFirst,
  restoreFocus,
  saveFocus,
  setBackgroundInert,
  trapTab,
} from '../lib/focus.js';

let modalPreviousFocus = null;

function trapModalTab(event) {
  const modal = $('#modal');
  if (!modal || modal.hidden) return;
  const card = $('.modal-card', modal);
  if (!card) return;
  trapTab(event, card);
}

export function openModal(title, bodyHtml) {
  const modal = $('#modal');
  if (!modal) return;
  if (modal.hidden) {
    modalPreviousFocus = saveFocus();
  }
  $('#modal-title').textContent = title;
  $('#modal-body').innerHTML = bodyHtml;
  modal.hidden = false;
  setBackgroundInert(modal, true);
  const card = $('.modal-card', modal);
  if (card) focusFirst(card);
}

export function closeModal({ restore = true } = {}) {
  const modal = $('#modal');
  const wasOpen = Boolean(modal && !modal.hidden);
  if (modal) {
    modal.hidden = true;
    setBackgroundInert(modal, false);
  }
  const prev = modalPreviousFocus;
  modalPreviousFocus = null;
  if (wasOpen && restore) {
    restoreFocus(prev);
  }
}

export function initModalShell() {
  $('#modal-close')?.addEventListener('click', closeModal);
  $('#modal')?.addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
  $('#modal')?.addEventListener('keydown', trapModalTab);
}
