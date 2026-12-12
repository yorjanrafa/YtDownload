/**
 * Manifest V3 service worker: sniffs media requests, tracks per-tab items in storage,
 * updates the badge, and bridges downloads to YtDownload Pro (local HTTP + Native Messaging).
 */

import {
  ext,
  localGet,
  localSet,
  sendNativeMessageCompat,
  sendTabMessageSafe,
  sessionGet,
  sessionRemove,
  sessionSet,
} from '../shared/compat.js';
import { classifyNetworkMedia, detectPlatform } from '../shared/media-rules.js';

const BRIDGE_HOST = '127.0.0.1';
const BRIDGE_PORTS = [45871, 45872, 45873, 45874, 45875];
const NATIVE_HOST_NAME = 'com.ytdownload.pro.host';
const MAX_ITEMS_PER_TAB = 15;

function tabKey(tabId) {
  return `tabMedia_${tabId}`;
}

async function getTabItems(tabId) {
  if (!Number.isInteger(tabId) || tabId < 0) return [];
  const key = tabKey(tabId);
  const res = await sessionGet({ [key]: [] });
  return Array.isArray(res[key]) ? res[key] : [];
}

async function saveTabItems(tabId, items) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  const trimmed = items.slice(0, MAX_ITEMS_PER_TAB);
  await sessionSet({ [tabKey(tabId)]: trimmed });
  await updateBadgeForTab(tabId, trimmed.length);
  await sendTabMessageSafe(tabId, { type: 'MEDIA_LIST_UPDATED', items: trimmed });
}

async function updateBadgeForTab(tabId, count) {
  try {
    const text = count > 0 ? String(count) : '';
    await ext.action.setBadgeText({ tabId, text });
    if (count > 0) {
      await ext.action.setBadgeBackgroundColor({ tabId, color: '#10b981' });
    }
  } catch {
    // Tab may already be closed
  }
}

async function upsertTabItem(tabId, item) {
  const existing = await getTabItems(tabId);
  const idx = existing.findIndex((entry) => entry.url === item.url);
  let updated;
  if (idx >= 0) {
    updated = [...existing];
    updated[idx] = { ...existing[idx], ...item };
  } else {
    updated = [item, ...existing];
  }
  await saveTabItems(tabId, updated);
  return updated;
}

function makePlatformItem(tab) {
  const platform = detectPlatform(tab.url);
  if (!platform) return null;
  const title = (tab.title || platform.name)
    .replace(/\s*-\s*YouTube(\s+Music)?$/i, '')
    .trim();
  return {
    id: `platform:${tab.url}`,
    url: tab.url,
    title: title || platform.name,
    mediaType: platform.mediaType,
    streamKind: 'platform',
    formatLabel: platform.name,
    mimeType: '',
    sizeBytes: null,
    referer: tab.url,
    isDirectStream: false,
    detectedAt: Date.now(),
  };
}

async function refreshPlatformItemForTab(tab) {
  if (!tab?.id || !tab.url) return;
  const item = makePlatformItem(tab);
  if (!item) return;
  await upsertTabItem(tab.id, item);
}

// --- Bridge communication (Hybrid: fast local HTTP -> Native Messaging auto-launch fallback) ---

async function findLocalPort() {
  const { lastBridgePort } = await sessionGet({ lastBridgePort: null });
  const ports = lastBridgePort
    ? [lastBridgePort, ...BRIDGE_PORTS.filter((p) => p !== lastBridgePort)]
    : BRIDGE_PORTS;

  for (const port of ports) {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 500);
      const resp = await fetch(`http://${BRIDGE_HOST}:${port}/api/health`, {
        signal: controller.signal,
      });
      clearTimeout(timer);
      if (resp.ok) {
        const data = await resp.json();
        if (data?.ok) {
          await sessionSet({ lastBridgePort: port });
          return { port, health: data };
        }
      }
    } catch {
      // Try next port
    }
  }
  return null;
}

async function getBridgeStatusAndDefaults() {
  const found = await findLocalPort();
  if (found) {
    let defaults = null;
    try {
      const resp = await fetch(`http://${BRIDGE_HOST}:${found.port}/api/defaults`);
      if (resp.ok) {
        const json = await resp.json();
        defaults = json.defaults || null;
      }
    } catch {
      // ignore
    }
    return {
      appRunning: true,
      nativeAvailable: true,
      port: found.port,
      health: found.health,
      defaults,
    };
  }

  // Fallback to Native Messaging so popup gets defaults and knows whether auto-launch works
  try {
    const ping = await sendNativeMessageCompat(NATIVE_HOST_NAME, { action: 'ping' });
    const defRes = await sendNativeMessageCompat(NATIVE_HOST_NAME, { action: 'get_defaults' });
    return {
      appRunning: Boolean(ping?.app_running),
      nativeAvailable: Boolean(ping?.ok),
      port: ping?.port || null,
      defaults: defRes?.defaults || null,
    };
  } catch (err) {
    return {
      appRunning: false,
      nativeAvailable: false,
      port: null,
      defaults: null,
      nativeError: err.message,
    };
  }
}

async function enqueueDownload(payload) {
  const found = await findLocalPort();
  if (found) {
    const resp = await fetch(`http://${BRIDGE_HOST}:${found.port}/api/enqueue`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok || !data?.ok) {
      throw new Error(data?.error || `Error HTTP ${resp.status}`);
    }
    return { ...data, launched: false };
  }

  // App is closed: use Native Messaging to auto-launch YtDownload Pro and enqueue
  const nativeRes = await sendNativeMessageCompat(NATIVE_HOST_NAME, {
    action: 'enqueue',
    payload,
  });
  if (!nativeRes?.ok) {
    throw new Error(
      nativeRes?.error || 'No se pudo conectar con YtDownload Pro (ni vía Native Messaging).'
    );
  }
  if (nativeRes.port) {
    await sessionSet({ lastBridgePort: nativeRes.port });
  }
  return nativeRes;
}

// --- Top-level synchronous MV3 listeners ---

ext.runtime.onInstalled.addListener(async () => {
  const current = await localGet({ floatingButtonEnabled: true });
  if (typeof current.floatingButtonEnabled !== 'boolean') {
    await localSet({ floatingButtonEnabled: true });
  }
});

ext.webRequest.onHeadersReceived.addListener(
  (details) => {
    if (details.tabId < 0) return;
    (async () => {
      let tabUrl = '';
      let tabTitle = '';
      try {
        const tab = await ext.tabs.get(details.tabId);
        tabUrl = tab?.url || '';
        tabTitle = tab?.title || '';
      } catch {
        return;
      }

      const hdrs = details.responseHeaders || [];
      const getHdr = (name) => {
        const found = hdrs.find((h) => h.name.toLowerCase() === name);
        return found ? found.value || '' : '';
      };

      const contentLenRaw = getHdr('content-length');
      const contentLength = contentLenRaw ? Number(contentLenRaw) : null;

      const mediaItem = classifyNetworkMedia({
        url: details.url,
        mimeType: getHdr('content-type'),
        contentLength,
        contentDisposition: getHdr('content-disposition'),
        tabUrl,
        tabTitle,
      });

      if (mediaItem) {
        await upsertTabItem(details.tabId, mediaItem);
      }
    })();
  },
  { urls: ['<all_urls>'], types: ['media', 'xmlhttprequest', 'other'] },
  ['responseHeaders']
);

ext.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  (async () => {
    if (changeInfo.url) {
      // Clear stale sniffed streams on page navigation while keeping fresh platform match
      const lastKey = `tabLastUrl_${tabId}`;
      const prev = await sessionGet({ [lastKey]: '' });
      if (prev[lastKey] !== changeInfo.url) {
        await sessionSet({ [lastKey]: changeInfo.url });
        await sessionRemove(tabKey(tabId));
        await updateBadgeForTab(tabId, 0);
      }
    }
    if (tab?.url && (changeInfo.status === 'complete' || changeInfo.title || changeInfo.url)) {
      await refreshPlatformItemForTab(tab);
    }
  })();
});

ext.tabs.onActivated.addListener(({ tabId }) => {
  (async () => {
    const items = await getTabItems(tabId);
    await updateBadgeForTab(tabId, items.length);
    try {
      const tab = await ext.tabs.get(tabId);
      if (tab?.url) await refreshPlatformItemForTab(tab);
    } catch {
      // ignore
    }
  })();
});

ext.tabs.onRemoved.addListener((tabId) => {
  sessionRemove([tabKey(tabId), `tabLastUrl_${tabId}`]);
});

ext.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    try {
      switch (message?.type) {
        case 'GET_TAB_MEDIA': {
          const tabId = message.tabId ?? sender.tab?.id;
          let items = await getTabItems(tabId);
          if (items.length === 0 && tabId >= 0) {
            try {
              const tab = await ext.tabs.get(tabId);
              if (tab?.url) {
                const plat = makePlatformItem(tab);
                if (plat) items = await upsertTabItem(tabId, plat);
              }
            } catch {
              // ignore
            }
          }
          sendResponse({ ok: true, items });
          break;
        }
        case 'DOM_MEDIA_SIGNAL': {
          const tabId = sender.tab?.id;
          if (!Number.isInteger(tabId) || tabId < 0) {
            sendResponse({ ok: false });
            break;
          }
          if (sender.tab?.url) {
            await refreshPlatformItemForTab(sender.tab);
          }
          const src = message.src;
          if (src && !src.startsWith('blob:')) {
            const classified = classifyNetworkMedia({
              url: src,
              mimeType: message.mimeType || (message.kind === 'audio' ? 'audio/mpeg' : 'video/mp4'),
              tabUrl: sender.tab?.url || '',
              tabTitle: sender.tab?.title || '',
            });
            if (classified) {
              await upsertTabItem(tabId, classified);
            }
          }
          const items = await getTabItems(tabId);
          sendResponse({ ok: true, items });
          break;
        }
        case 'ADD_CURRENT_PAGE': {
          const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
          if (!tab?.url) {
            sendResponse({ ok: false, error: 'No se encontró una pestaña activa válida.' });
            break;
          }
          const pageItem = makePlatformItem(tab) || {
            id: `page:${tab.url}`,
            url: tab.url,
            title: tab.title || tab.url,
            mediaType: 'video',
            streamKind: 'page',
            formatLabel: 'Página',
            mimeType: '',
            sizeBytes: null,
            referer: tab.url,
            isDirectStream: false,
            detectedAt: Date.now(),
          };
          const items = await upsertTabItem(tab.id, pageItem);
          sendResponse({ ok: true, items, selected: pageItem });
          break;
        }
        case 'CLEAR_TAB_MEDIA': {
          const tabId = message.tabId;
          if (Number.isInteger(tabId) && tabId >= 0) {
            await saveTabItems(tabId, []);
          }
          sendResponse({ ok: true });
          break;
        }
        case 'GET_BRIDGE_STATUS': {
          const status = await getBridgeStatusAndDefaults();
          sendResponse({ ok: true, ...status });
          break;
        }
        case 'ENQUEUE_MEDIA': {
          const result = await enqueueDownload(message.payload || {});
          sendResponse(result);
          break;
        }
        case 'SET_FLOATING_PREF': {
          const enabled = Boolean(message.enabled);
          await localSet({ floatingButtonEnabled: enabled });
          sendResponse({ ok: true, enabled });
          break;
        }
        default:
          sendResponse({ ok: false, error: 'Mensaje desconocido' });
      }
    } catch (err) {
      sendResponse({ ok: false, error: err?.message || String(err) });
    }
  })();
  return true;
});
