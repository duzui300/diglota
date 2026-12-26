import { bindConfirmAction } from '../../lib/confirm-action.js';
import { $, $$, escapeHtml } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { runFocusPreservingAction } from '../../lib/busy-action.js';
import { api } from '../../lib/api.js';
import { emitLibraryChanged } from '../../lib/events.js';
import { restoreFocus } from '../../lib/focus.js';
import { refreshDuePill, store } from '../../lib/state.js';
import { openImport, openSettings } from '../../modals/modals.js';

export function wireOnboardingButtons(view, { onDismissFocus }) {
  $('#onboarding-weave', view)?.addEventListener('click', () => openImport());
  $('#onboarding-connect-ai', view)?.addEventListener('click', openSettings);
  $('#onboarding-dismiss', view)?.addEventListener('click', () => {
    store.set('onboardingDismissed', true);
    $('#onboarding-strip', view)?.remove();
    onDismissFocus?.();
  });
}

export function wireRemoveLesson(scope, view, { onDeleted, registerCleanup }) {
  $$('[data-remove-lesson]', scope).forEach((button) => {
    const handle = bindConfirmAction(button, {
      confirmText: 'Remove it?',
      confirmAriaLabel: button.getAttribute('aria-label')
        ? `${button.getAttribute('aria-label')} — press again to confirm`
        : '',
      announceMessage: 'Press again to remove this lesson, or Escape to cancel.',
      stopPropagation: true,
      onConfirm: async () => {
        await runFocusPreservingAction(button, async () => {
          const slug = button.dataset.removeLesson;
          const cards = $$('.card[data-slug]', view);
          const idx = cards.findIndex((card) => card.dataset.slug === slug);
          const nextSlug = idx >= 0 && idx + 1 < cards.length ? cards[idx + 1].dataset.slug : '';
          const prevSlug = idx > 0 ? cards[idx - 1].dataset.slug : '';
          try {
            const result = await api(`/api/article/${encodeURIComponent(slug)}`, { method: 'DELETE' });
            emitLibraryChanged();
            toast(`Removed. Your ${result.words_kept} saved words stay in the deck.`);
            await onDeleted([nextSlug, prevSlug].filter(Boolean));
          } catch (err) {
            handle.disarm();
            toast(err.message, 'err');
          }
        });
      },
    });
    registerCleanup?.(handle.destroy);
  });
}

export function wireWorthSavingButtons(view, { onSaved }) {
  $$('[data-worth]', view).forEach((button) => button.addEventListener('click', async (event) => {
    event.stopPropagation();
    let saved = false;
    await runFocusPreservingAction(
      button,
      async () => {
        try {
          const result = await api('/api/word/save', {
            method: 'POST',
            body: {
              term: button.dataset.term,
              lemma: button.dataset.worth,
              gloss: button.dataset.gloss || null,
              article_slug: button.dataset.slug || null,
              context: button.dataset.context || null,
            },
          });
          saved = true;
          onSaved?.();
          button.innerHTML = `${escapeHtml(button.dataset.term)} saved`;
          toast(`Saved. Your deck now holds ${result.total} words.`);
          refreshDuePill();
        } catch (err) {
          toast(err.message, 'err');
        }
      },
      { keepDisabled: () => saved },
    );
  }));
}

export function focusDismissFallback(view, selector) {
  const target = $(selector, view);
  if (target && !target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
  restoreFocus(target || $('#library-search', view), view);
}
