import { initModalShell } from './modal-shell.js';
import { initPopoverListeners } from './lookup-popover.js';

export { parseSseFrame, streamSse } from '../lib/sse.js';
export { closeModal, openModal } from './modal-shell.js';
export {
  closePopover,
  consumeDismissedPopoverAnchor,
  createFrameScheduler,
  explainPassage,
  lookupWord,
  paintEntry,
  placePopover,
  setLookupPanel,
  showLookupPanel,
} from './lookup-popover.js';
export {
  focusSelectionBar,
  hideSelectionBar,
  streamSelectionExplain,
  streamSelectionTranslate,
  wireSelectionBar,
} from './selection-bar.js';

let overlaysInitialized = false;

export function initOverlays() {
  if (overlaysInitialized || typeof document === 'undefined') return;
  overlaysInitialized = true;
  initModalShell();
  initPopoverListeners();
}
