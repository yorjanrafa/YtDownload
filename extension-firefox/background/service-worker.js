/**
 * Manifest V3 service worker: sniffs media requests, tracks per-tab items in storage,
 * handles context menus + optional browser download interception, passes session cookies
 * securely in memory, and bridges to YtDownload Pro (local HTTP + Native Messaging).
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
import {
  classifyNetworkMedia,
  deriveThumbnailUrl,
  detectPlatform,
  extractFilename,
  getUrlExtension,
  isGenericMediaName,
  sanitizeThumbnailUrl,
  shouldInterceptBrowserDownload,
} from '../shared/media-rules.js';

const BRIDGE_HOST = '127.0.0.1';
const BRIDGE_PORTS = [45871, 45872, 45873, 45874, 45875];
const NATIVE_HOST_NAME = 'com.ytdownload.pro.host';
const MAX_ITEMS_PER_TAB = 15;
const CONTEXT_MENU_ID = 'ytdownload-pro-download';

function tabKey(tabId) {
  return `tabMedia_${tabId}`;
}

function tabThumbKey(tabId) {
  return `tabThumb_${tabId}`;
}

async function getTabThumb(tabId) {
  if (!Number.isInteger(tabId) || tabId < 0) return '';
  const key = tabThumbKey(tabId);
  const res = await sessionGet({ [key]: '' });
  return sanitizeThumbnailUrl(res[key] || '');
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

async function upgradeTabItemTitles(tabId, rawTitle) {
  const cleanTitle = String(rawTitle || '').replace(/\s+/g, ' ').trim();
  if (!Number.isInteger(tabId) || tabId < 0 || !cleanTitle || isGenericMediaName(cleanTitle)) {
    return;
  }
  const existing = await getTabItems(tabId);
  if (existing.length === 0) return;
  let changed = false;
  const updated = existing.map((item) => {
    if (item.streamKind === 'platform') return item;
    if (!item.title || item.title === item.url || isGenericMediaName(item.title)) {
      changed = true;
      return { ...item, title: cleanTitle };
    }
    return item;
  });
  if (changed) {
    await saveTabItems(tabId, updated);
  }
}

async function backfillTabThumbnails(tabId, rawThumbUrl) {
  const cleanThumb = sanitizeThumbnailUrl(rawThumbUrl);
  if (!Number.isInteger(tabId) || tabId < 0 || !cleanThumb) return;
  const existingThumb = await getTabThumb(tabId);
  const shouldStoreThumb = !existingThumb || (!existingThumb.startsWith('https://') && cleanThumb.startsWith('https://'));
  if (shouldStoreThumb) {
    await sessionSet({ [tabThumbKey(tabId)]: cleanThumb });
  }
  const existing = await getTabItems(tabId);
  if (existing.length === 0) return;
  let changed = false;
  const updated = existing.map((item) => {
    if (!item.thumbnailUrl) {
      changed = true;
      return { ...item, thumbnailUrl: cleanThumb };
    }
    return item;
  });
  if (changed) {
    await saveTabItems(tabId, updated);
  }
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
    thumbnailUrl: deriveThumbnailUrl(tab.url),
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

// --- Session cookie extraction (in-memory only) ---

async function collectCookiesHeader(targetUrl, refererUrl = '') {
  if (!ext.cookies?.getAll) return '';
  const { sendCookies = true } = await localGet({ sendCookies: true });
  if (!sendCookies) return '';

  const cookieMap = new Map();
  for (const url of [refererUrl, targetUrl]) {
    if (!url || (!url.startsWith('http://') && !url.startsWith('https://'))) continue;
    try {
      const list = await ext.cookies.getAll({ url });
      for (const c of list || []) {
        if (c?.name) cookieMap.set(c.name, c.value || '');
      }
    } catch {
      // Ignore permission or URL parse issues
    }
  }
  if (cookieMap.size === 0) return '';
  return Array.from(cookieMap.entries())
    .map(([k, v]) => `${k}=${v}`)
    .join('; ');
}

// --- Bridge communication ---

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

async function focusAppWindow() {
  const found = await findLocalPort();
  if (found) {
    const resp = await fetch(`http://${BRIDGE_HOST}:${found.port}/api/focus`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    return { ok: resp.ok, launched: false };
  }
  const nativeRes = await sendNativeMessageCompat(NATIVE_HOST_NAME, { action: 'ensure_app' });
  return { ok: Boolean(nativeRes?.ok), launched: Boolean(nativeRes?.launched) };
}

async function enqueueDownload(rawPayload) {
  const payload = { ...rawPayload };
  if (!payload.cookies && payload.url) {
    const cookieHdr = await collectCookiesHeader(payload.url, payload.referer || '');
    if (cookieHdr) payload.cookies = cookieHdr;
  }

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

async function showTabToast(tabId, message, isError = false) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  await sendTabMessageSafe(tabId, { type: 'SHOW_TOAST', message, isError });
}

// --- Top-level synchronous MV3 listeners ---

ext.runtime.onInstalled.addListener(async () => {
  const defaults = await localGet({
    floatingButtonEnabled: true,
    sendCookies: true,
    interceptDownloads: false,
    ignoredDomains: [],
  });
  await localSet(defaults);

  try {
    ext.contextMenus.removeAll(() => {
      ext.contextMenus.create({
        id: CONTEXT_MENU_ID,
        title: 'Descargar con YtDownload Pro',
        contexts: ['link', 'video', 'audio', 'page'],
      });
    });
  } catch {
    // Ignore if unavailable
  }
});

ext.contextMenus.onClicked.addListener((info, tab) => {
  (async () => {
    const targetUrl = info.srcUrl || info.linkUrl || info.pageUrl || tab?.url;
    if (!targetUrl) return;
    const isDirect = Boolean(info.srcUrl || (info.linkUrl && getUrlExtension(info.linkUrl)));
    try {
      const status = await getBridgeStatusAndDefaults();
      const def = status.defaults || {};
      const urlTitle = extractFilename(targetUrl, '', '');
      const cleanTabTitle = String(tab?.title || '').trim();
      const resolvedTitle =
        cleanTabTitle && (!urlTitle || isGenericMediaName(urlTitle))
          ? cleanTabTitle
          : (urlTitle || cleanTabTitle || targetUrl);
      const cachedThumb = tab?.id >= 0 ? await getTabThumb(tab.id) : '';
      const res = await enqueueDownload({
        url: targetUrl,
        title: resolvedTitle,
        thumbnail_url: cachedThumb || deriveThumbnailUrl(targetUrl) || '',
        media_type: info.mediaType === 'audio' ? 'audio' : (def.media_type || 'video'),
        output_format: info.mediaType === 'audio' ? 'mp3' : (def.output_format || 'mp4'),
        quality: def.quality || 'Mejor',
        segments: def.segments || 4,
        is_direct_stream: isDirect,
        referer: tab?.url || info.pageUrl || '',
        user_agent: navigator.userAgent,
      });
      await showTabToast(
        tab?.id,
        res.launched ? 'YtDownload Pro iniciada y descarga encolada.' : 'Enviado a YtDownload Pro.'
      );
    } catch (err) {
      await showTabToast(tab?.id, err?.message || 'Error al enviar a YtDownload Pro.', true);
    }
  })();
});

ext.downloads.onCreated.addListener((downloadItem) => {
  (async () => {
    const { interceptDownloads = false } = await localGet({ interceptDownloads: false });
    if (!interceptDownloads) return;

    const url = downloadItem.finalUrl || downloadItem.url;
    if (
      !shouldInterceptBrowserDownload({
        url,
        filename: downloadItem.filename || '',
        mime: downloadItem.mime || '',
        fileSize: downloadItem.fileSize || downloadItem.totalBytes || 0,
      })
    ) {
      return;
    }

    try {
      await ext.downloads.cancel(downloadItem.id);
      await ext.downloads.erase({ id: downloadItem.id });
    } catch {
      // Download may finish too fast to cancel
    }

    try {
      const status = await getBridgeStatusAndDefaults();
      const def = status.defaults || {};
      const extFromUrl = getUrlExtension(url);
      await enqueueDownload({
        url,
        title: extractFilename(url, '', downloadItem.filename || 'descarga'),
        media_type: (downloadItem.mime || '').startsWith('audio/') ? 'audio' : 'video',
        output_format: extFromUrl || def.output_format || 'mp4',
        quality: def.quality || 'Mejor',
        segments: def.segments || 8,
        is_direct_stream: true,
        referer: downloadItem.referrer || '',
        user_agent: navigator.userAgent,
      });
      const [activeTab] = await ext.tabs.query({ active: true, currentWindow: true });
      await showTabToast(activeTab?.id, 'Descarga acelerada enviada a YtDownload Pro.');
    } catch {
      // Ignore if bridge unavailable
    }
  })();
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
      const cachedThumb = await getTabThumb(details.tabId);

      const mediaItem = classifyNetworkMedia({
        url: details.url,
        mimeType: getHdr('content-type'),
        contentLength,
        contentDisposition: getHdr('content-disposition'),
        tabUrl,
        tabTitle,
        thumbnailUrl: cachedThumb,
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
      const lastKey = `tabLastUrl_${tabId}`;
      const prev = await sessionGet({ [lastKey]: '' });
      if (prev[lastKey] !== changeInfo.url) {
        await sessionSet({ [lastKey]: changeInfo.url });
        await sessionRemove([tabKey(tabId), tabThumbKey(tabId)]);
        await updateBadgeForTab(tabId, 0);
      }
    }
    if (tab?.url && (changeInfo.status === 'complete' || changeInfo.title || changeInfo.url)) {
      await refreshPlatformItemForTab(tab);
      if (changeInfo.title) {
        await upgradeTabItemTitles(tabId, changeInfo.title);
      }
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
  sessionRemove([tabKey(tabId), tabThumbKey(tabId), `tabLastUrl_${tabId}`]);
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
        case 'PAGE_META_SIGNAL': {
          const tabId = sender.tab?.id;
          if (!Number.isInteger(tabId) || tabId < 0) {
            sendResponse({ ok: false });
            break;
          }
          if (message.title) {
            await upgradeTabItemTitles(tabId, message.title);
          }
          if (message.thumbnailUrl) {
            await backfillTabThumbnails(tabId, message.thumbnailUrl);
          }
          sendResponse({ ok: true });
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
          if (message.title) {
            await upgradeTabItemTitles(tabId, message.title);
          }
          if (message.thumbnailUrl) {
            await backfillTabThumbnails(tabId, message.thumbnailUrl);
          }
          const cachedThumb = await getTabThumb(tabId);
          const src = message.src;
          if (src && !src.startsWith('blob:')) {
            const classified = classifyNetworkMedia({
              url: src,
              mimeType: message.mimeType || (message.kind === 'audio' ? 'audio/mpeg' : 'video/mp4'),
              tabUrl: sender.tab?.url || '',
              tabTitle: sender.tab?.title || message.title || '',
              thumbnailUrl: message.thumbnailUrl || cachedThumb,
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
          const cachedThumb = await getTabThumb(tab.id);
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
            thumbnailUrl: deriveThumbnailUrl(tab.url) || cachedThumb,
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
        case 'FOCUS_APP': {
          const res = await focusAppWindow();
          sendResponse(res);
          break;
        }
        case 'ENQUEUE_MEDIA': {
          const payload = { ...(message.payload || {}) };
          const tabTitle = String(sender.tab?.title || '').replace(/\s+/g, ' ').trim();
          if (
            tabTitle &&
            !isGenericMediaName(tabTitle) &&
            (!payload.title || payload.title === payload.url || isGenericMediaName(payload.title))
          ) {
            payload.title = tabTitle;
          }
          if (!sanitizeThumbnailUrl(payload.thumbnail_url)) {
            const tabId = sender.tab?.id;
            const cachedThumb = Number.isInteger(tabId) && tabId >= 0 ? await getTabThumb(tabId) : '';
            const derived = cachedThumb || deriveThumbnailUrl(payload.referer || '') || deriveThumbnailUrl(payload.url || '');
            if (derived) payload.thumbnail_url = derived;
          }
          const result = await enqueueDownload(payload);
          sendResponse(result);
          break;
        }
        case 'IGNORE_DOMAIN': {
          const domain = String(message.domain || '').toLowerCase().trim();
          const { ignoredDomains = [] } = await localGet({ ignoredDomains: [] });
          if (domain && !ignoredDomains.includes(domain)) {
            await localSet({ ignoredDomains: [...ignoredDomains, domain] });
          }
          sendResponse({ ok: true });
          break;
        }
        case 'UNIGNORE_DOMAIN': {
          const domain = String(message.domain || '').toLowerCase().trim();
          const { ignoredDomains = [] } = await localGet({ ignoredDomains: [] });
          await localSet({ ignoredDomains: ignoredDomains.filter((d) => d !== domain) });
          sendResponse({ ok: true });
          break;
        }
        case 'SET_PREFS': {
          const updates = {};
          if (typeof message.floatingButtonEnabled === 'boolean') {
            updates.floatingButtonEnabled = message.floatingButtonEnabled;
          }
          if (typeof message.sendCookies === 'boolean') {
            updates.sendCookies = message.sendCookies;
          }
          if (typeof message.interceptDownloads === 'boolean') {
            updates.interceptDownloads = message.interceptDownloads;
          }
          await localSet(updates);
          sendResponse({ ok: true, ...updates });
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
