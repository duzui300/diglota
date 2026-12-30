import { createApiClient } from './vendor/api.js';
import { installGlobalErrorHandlers, logError, logWarn } from './vendor/diag.js';
import { installExtensionDiagnosticsSink } from './lib/contracts.js';
import { discoverServer, normalizeServerUrl } from './lib/server.js';
import { submitImportAndTrack } from './lib/import-pipeline.js';
import { createSwJobsManager, POLL_ALARM } from './lib/sw-jobs.js';
import { createContextMenuWeaveHandler, registerContextMenus } from './lib/sw-context-menu.js';
import { createMessageRouter } from './lib/sw-router.js';

export function createServiceWorkerController({
  chromeApi = typeof chrome !== 'undefined' ? chrome : null,
  createApiClientImpl = createApiClient,
  discoverServerImpl = discoverServer,
  normalizeServerUrlImpl = normalizeServerUrl,
  submitImportAndTrackImpl = submitImportAndTrack,
  logWarnImpl = logWarn,
  logErrorImpl = logError,
} = {}) {
  const jobsManager = createSwJobsManager({
    chromeApi,
    createApiClientImpl,
    discoverServerImpl,
    normalizeServerUrlImpl,
    logWarnImpl,
  });

  const handleContextMenuWeave = createContextMenuWeaveHandler({
    chromeApi,
    jobsManager,
    createApiClientImpl,
    submitImportAndTrackImpl,
    logWarnImpl,
  });

  const router = createMessageRouter({
    jobsManager,
    normalizeServerUrlImpl,
    logErrorImpl,
  });

  function bind() {
    chromeApi.runtime?.onInstalled?.addListener(() => {
      registerContextMenus(chromeApi);
    });

    chromeApi.runtime?.onStartup?.addListener(() => {
      jobsManager.pollJobsNow().catch((err) => {
        logWarnImpl('sw', 'Startup job poll failed', err);
      });
    });

    chromeApi.contextMenus?.onClicked?.addListener((info, tab) => {
      handleContextMenuWeave(info, tab).catch((err) => {
        logErrorImpl('sw', 'Context menu weave failed', err);
      });
    });

    chromeApi.alarms?.onAlarm?.addListener((alarm) => {
      if (alarm?.name === POLL_ALARM) {
        jobsManager.pollJobsNow().catch((err) => {
          logWarnImpl('sw', 'Alarm job poll failed', err);
        });
      }
    });

    chromeApi.notifications?.onClicked?.addListener((notificationId) => {
      jobsManager.handleNotificationClick(notificationId).catch((err) => {
        logWarnImpl('sw', 'Notification click handler failed', err);
      });
    });

    chromeApi.runtime?.onMessage?.addListener(router.onMessage);
  }

  return {
    jobsManager,
    handleContextMenuWeave,
    handleAction: router.handleAction,
    onMessage: router.onMessage,
    registerContextMenus: () => registerContextMenus(chromeApi),
    bind,
  };
}

if (typeof chrome !== 'undefined' && chrome?.runtime?.onMessage) {
  installExtensionDiagnosticsSink(chrome);
  installGlobalErrorHandlers('extension-sw');
  const controller = createServiceWorkerController();
  controller.bind();
}
