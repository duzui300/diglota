/**
 * Encapsulated state store and lightweight unidirectional event channel
 * for the Diglota browser extension popup.
 */

import { DEFAULT_CHOICE } from './contracts.js';

export const POPUP_EVENTS = Object.freeze({
  STATUS_REFRESHED: 'statusRefreshed',
  INSPECT_NEEDED: 'inspectNeeded',
  CAPTURE_STATE_CHANGED: 'captureStateChanged',
  DUPLICATE_CLEARED: 'duplicateCleared',
  SWITCH_TO_PASTE: 'switchToPaste',
  JOBS_UPDATED: 'jobsUpdated',
});

function createDefaultBackingState() {
  return {
    baseUrl: null,
    status: null,
    api: null,
    options: null,
    choice: { ...DEFAULT_CHOICE },
    capture: null,
    recoveryContext: null,
    inspect: null,
    inspectSeq: 0,
    inspectController: null,
    bootSeq: 0,
    submitting: false,
    mode: 'page',
    jobs: [],
    lastJobStatuses: new Map(),
    jobStatusesInitialized: false,
    lastAnnouncements: new Map(),
    theme: 'paper',
  };
}

function normalizeBackingState(backingState) {
  if (!backingState) return createDefaultBackingState();
  if (!backingState.choice || typeof backingState.choice !== 'object') {
    backingState.choice = { ...DEFAULT_CHOICE };
  }
  if (!Array.isArray(backingState.jobs)) {
    backingState.jobs = [];
  }
  if (!(backingState.lastJobStatuses instanceof Map)) {
    backingState.lastJobStatuses = new Map();
  }
  if (!(backingState.lastAnnouncements instanceof Map)) {
    backingState.lastAnnouncements = new Map();
  }
  if (typeof backingState.inspectSeq !== 'number') {
    backingState.inspectSeq = 0;
  }
  if (typeof backingState.bootSeq !== 'number') {
    backingState.bootSeq = 0;
  }
  if (typeof backingState.mode !== 'string' || !backingState.mode) {
    backingState.mode = 'page';
  }
  if (backingState.recoveryContext === undefined) {
    backingState.recoveryContext = null;
  }
  if (typeof backingState.theme !== 'string' || !backingState.theme) {
    backingState.theme = 'paper';
  }
  return backingState;
}

export function createPopupStore({ backingState = null } = {}) {
  const data = normalizeBackingState(backingState);
  const listeners = new Map();

  function on(eventName, listener) {
    if (typeof listener !== 'function') return () => {};
    if (!listeners.has(eventName)) {
      listeners.set(eventName, new Set());
    }
    const bucket = listeners.get(eventName);
    bucket.add(listener);
    return () => {
      bucket.delete(listener);
    };
  }

  function emit(eventName, payload) {
    const bucket = listeners.get(eventName);
    if (!bucket || bucket.size === 0) return;
    for (const listener of [...bucket]) {
      listener(payload);
    }
  }

  const store = {
    __isPopupStore: true,

    // Event channel
    on,
    emit,

    // Connection state
    getBaseUrl: () => data.baseUrl,
    setBaseUrl: (baseUrl) => {
      data.baseUrl = baseUrl ?? null;
    },
    getStatus: () => data.status,
    setStatus: (status) => {
      data.status = status ?? null;
    },
    getApi: () => data.api,
    setApi: (api) => {
      data.api = api ?? null;
    },
    setConnection: ({ baseUrl = null, status = null, api = null } = {}) => {
      data.baseUrl = baseUrl;
      data.status = status;
      data.api = api;
    },
    clearConnection: () => {
      data.baseUrl = null;
      data.status = null;
      data.api = null;
    },

    // Options and weave choice
    getOptions: () => data.options,
    setOptions: (options) => {
      data.options = options ?? null;
    },
    getChoice: () => ({ ...DEFAULT_CHOICE, ...(data.choice || {}) }),
    setChoice: (choice) => {
      data.choice = { ...DEFAULT_CHOICE, ...(choice || {}) };
    },
    mergeChoice: (patch) => {
      data.choice = { ...DEFAULT_CHOICE, ...(data.choice || {}), ...(patch || {}) };
    },

    // Capture and preflight inspection
    getCapture: () => data.capture,
    setCapture: (capture) => {
      data.capture = capture ?? null;
    },
    getRecoveryContext: () => (data.recoveryContext ? { ...data.recoveryContext } : null),
    setRecoveryContext: (ctx) => {
      data.recoveryContext = ctx && typeof ctx === 'object' ? { ...ctx } : null;
    },
    clearRecoveryContext: () => {
      data.recoveryContext = null;
    },
    getInspect: () => data.inspect,
    setInspect: (inspect) => {
      data.inspect = inspect ?? null;
    },
    clearInspectDuplicate: () => {
      if (data.inspect && typeof data.inspect === 'object' && data.inspect.duplicate) {
        data.inspect = { ...data.inspect, duplicate: null };
      }
    },
    getInspectSeq: () => data.inspectSeq,
    nextInspectSeq: () => {
      data.inspectSeq += 1;
      return data.inspectSeq;
    },
    getInspectController: () => data.inspectController,
    setInspectController: (controller) => {
      data.inspectController = controller ?? null;
    },
    getMode: () => data.mode,
    setMode: (mode) => {
      data.mode = mode;
    },

    // Boot sequence
    getBootSeq: () => data.bootSeq,
    nextBootSeq: () => {
      data.bootSeq += 1;
      return data.bootSeq;
    },

    // Submit state
    isSubmitting: () => Boolean(data.submitting),
    setSubmitting: (submitting) => {
      data.submitting = Boolean(submitting);
    },

    // Jobs and status transition tracking
    getJobs: () => data.jobs,
    setJobs: (jobs) => {
      data.jobs = Array.isArray(jobs) ? jobs : [];
    },
    findJob: (jobId) => (
      jobId ? data.jobs.find((item) => item.id === jobId) || null : null
    ),
    getLastJobStatuses: () => data.lastJobStatuses,
    isJobStatusesInitialized: () => Boolean(data.jobStatusesInitialized),
    setJobStatusTracking: (nextStatuses, initialized = true) => {
      data.lastJobStatuses = nextStatuses instanceof Map ? nextStatuses : new Map();
      data.jobStatusesInitialized = Boolean(initialized);
    },

    // Theme
    getTheme: () => data.theme,
    setTheme: (theme) => {
      data.theme = theme;
    },

    // Live-region announcement deduplication
    getLastAnnouncement: (key) => data.lastAnnouncements.get(key),
    setLastAnnouncement: (key, text) => {
      data.lastAnnouncements.set(key, text);
    },
    clearAnnouncement: (key) => {
      data.lastAnnouncements.delete(key);
    },
    getLastAnnouncementsMap: () => data.lastAnnouncements,

    // Backward-compatible state facade for createPopupController().state
    createStateFacade: () => ({
      get baseUrl() { return store.getBaseUrl(); },
      set baseUrl(val) { store.setBaseUrl(val); },
      get status() { return store.getStatus(); },
      set status(val) { store.setStatus(val); },
      get api() { return store.getApi(); },
      set api(val) { store.setApi(val); },
      get options() { return store.getOptions(); },
      set options(val) { store.setOptions(val); },
      get choice() { return data.choice; },
      set choice(val) { store.setChoice(val); },
      get capture() { return store.getCapture(); },
      set capture(val) { store.setCapture(val); },
      get recoveryContext() { return store.getRecoveryContext(); },
      set recoveryContext(val) { store.setRecoveryContext(val); },
      get inspect() { return store.getInspect(); },
      set inspect(val) { store.setInspect(val); },
      get inspectSeq() { return store.getInspectSeq(); },
      set inspectSeq(val) { data.inspectSeq = Number(val) || 0; },
      get inspectController() { return store.getInspectController(); },
      set inspectController(val) { store.setInspectController(val); },
      get bootSeq() { return store.getBootSeq(); },
      set bootSeq(val) { data.bootSeq = Number(val) || 0; },
      get submitting() { return store.isSubmitting(); },
      set submitting(val) { store.setSubmitting(val); },
      get mode() { return store.getMode(); },
      set mode(val) { store.setMode(val); },
      get jobs() { return store.getJobs(); },
      set jobs(val) { store.setJobs(val); },
      get lastJobStatuses() { return store.getLastJobStatuses(); },
      set lastJobStatuses(val) { data.lastJobStatuses = val instanceof Map ? val : new Map(); },
      get jobStatusesInitialized() { return store.isJobStatusesInitialized(); },
      set jobStatusesInitialized(val) { data.jobStatusesInitialized = Boolean(val); },
      get lastAnnouncements() { return store.getLastAnnouncementsMap(); },
      set lastAnnouncements(val) { data.lastAnnouncements = val instanceof Map ? val : new Map(); },
      get theme() { return store.getTheme(); },
      set theme(val) { store.setTheme(val); },
    }),
  };

  return store;
}

export function ensurePopupStore(store, legacyState = null) {
  if (store && store.__isPopupStore) return store;
  return createPopupStore({ backingState: legacyState });
}
