import { $, escapeHtml } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { baseName, targetName } from '../lib/language.js';
import { prefs, savePref } from '../lib/state.js';
import { openModal } from '../components/overlays.js';

function isMacPlatform() {
  if (typeof navigator === 'undefined') return false;
  return /(Mac|iPhone|iPad|iPod)/i.test(navigator.platform || navigator.userAgent || '');
}

function shortcutRow(keys, desc, { singleKey = false } = {}) {
  const rowClass = singleKey ? ' class="is-single-key"' : '';
  const statusBadge = singleKey ? ' <span class="shortcut-status">Off</span>' : '';
  return `<tr${rowClass}>
    <td class="shortcuts-keys">${keys}</td>
    <td>${escapeHtml(desc)}${statusBadge}</td>
  </tr>`;
}

export function openShortcutsModal() {
  const mod = isMacPlatform() ? '⌘' : 'Ctrl';
  const langLabel = targetName();
  const baseLabel = baseName();
  const enabled = prefs.shortcutsEnabled !== false;

  openModal('Keyboard shortcuts', `
    <div class="shortcuts-toggle-bar">
      <label class="toggle" for="shortcuts-enabled-toggle">
        <input type="checkbox" id="shortcuts-enabled-toggle" ${enabled ? 'checked' : ''}>
        <span>Enable single-key shortcuts (<code>?</code>, reader, and review keys)</span>
      </label>
      <p class="small muted" style="margin:6px 0 0">${mod}+K and Esc always remain active.</p>
    </div>
    <div class="shortcuts-grid${enabled ? '' : ' is-muted'}" id="shortcuts-grid">
      <section class="shortcuts-group">
        <h3>Global</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow(`<kbd class="kbd">${mod}</kbd> + <kbd class="kbd">K</kbd>`, 'Open quick switcher')}
            ${shortcutRow('<kbd class="kbd">?</kbd>', 'Show keyboard shortcuts', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">Esc</kbd>', 'Close palette, dialog, popover, or stop reading aloud')}
          </tbody>
        </table>
      </section>
      <section class="shortcuts-group">
        <h3>Reader</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow('<kbd class="kbd">G</kbd>', 'Cycle inline glosses (Adaptive / All / Off)', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">F</kbd>', `Fade ${baseLabel} text`, { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">E</kbd>', `Toggle ${langLabel} only`, { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">R</kbd>', 'Play or pause read aloud', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">[</kbd> / <kbd class="kbd">]</kbd>', 'Previous / next sentence while reading aloud', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">-</kbd> / <kbd class="kbd">+</kbd>', 'Slower / faster read-aloud speed', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">S</kbd>', 'Speak selected text', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">Shift</kbd> + Click', 'Quick-save a word to your deck')}
            ${shortcutRow('<kbd class="kbd">Alt</kbd> + Click', 'Read aloud from that sentence')}
          </tbody>
        </table>
      </section>
      <section class="shortcuts-group">
        <h3>Review</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow('<kbd class="kbd">Space</kbd>', 'Reveal answer (or check typed answer)', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd>', 'Rate card: Again, Hard, Good, Easy', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">S</kbd>', 'Hear pronunciation', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">Z</kbd>', 'Undo last rating', { singleKey: true })}
          </tbody>
        </table>
      </section>
    </div>`);

  const toggle = $('#shortcuts-enabled-toggle');
  const grid = $('#shortcuts-grid');
  if (toggle) {
    toggle.addEventListener('change', () => {
      savePref('shortcutsEnabled', toggle.checked);
      if (grid) grid.classList.toggle('is-muted', !toggle.checked);
      toast(toggle.checked ? 'Single-key shortcuts enabled' : 'Single-key shortcuts disabled');
    });
  }
}
