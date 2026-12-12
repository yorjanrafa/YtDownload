/**
 * Extension popup logic: live media list updates, quick video/audio selector,
 * copy URL action, muted-domains manager, and desktop focus/enqueue bridge.
 */

import { ext, localGet } from '../shared/compat.js';
import { formatBytes } from '../shared/media-rules.js';

const VIDEO_FORMATS = ['mp4', 'mkv', 'webm'];
const AUDIO_FORMATS = ['mp3', 'm4a', 'flac', 'opus', 'wav'];

const bridgePill = document.getElementById('bridge-pill');
const bridgeText = document.getElementById('bridge-text');
const focusAppBtn = document.getElementById('focus-app-btn');
const mediaListEl = document.getElementById('media-list');
const emptyStateEl = document.getElementById('empty-state');
const selectedThumbEl = document.getElementById('selected-thumb');
const selectedBannerEl = document.getElementById('selected-label');
const detectPageBtn = document.getElementById('detect-page-btn');
const clearListBtn = document.getElementById('clear-list-btn');
const formEl = document.getElementById('download-form');
const typeVideoRadio = document.getElementById('type-video');
const typeAudioRadio = document.getElementById('type-audio');
const formatSelect = document.getElementById('format-select');
const videoQualityField = document.getElementById('video-quality-field');
const qualitySelect = document.getElementById('quality-select');
const audioQualityField = document.getElementById('audio-quality-field');
const audioQualitySelect = document.getElementById('audio-quality-select');
const segmentsSelect = document.getElementById('segments-select');
const floatingToggle = document.getElementById('floating-toggle');
const cookiesToggle = document.getElementById('cookies-toggle');
const interceptToggle = document.getElementById('intercept-toggle');
const mutedDomainsWrap = document.getElementById('muted-domains-wrap');
const mutedDomainsList = document.getElementById('muted-domains-list');
const enqueueBtn = document.getElementById('enqueue-btn');
const statusMsgEl = document.getElementById('status-msg');

let activeTab = null;
let mediaItems = [];
let selectedItem = null;
let appDefaults = {
  media_type: 'video',
  output_format: 'mp4',
  quality: 'Mejor',
  audio_quality: '192',
  segments: 4,
};

function getSelectedMediaType() {
  return typeAudioRadio.checked ? 'audio' : 'video';
}

function syncFormatOptions(preferredFormat = null) {
  const isAudio = getSelectedMediaType() === 'audio';
  const list = isAudio ? AUDIO_FORMATS : VIDEO_FORMATS;
  const previous = preferredFormat || formatSelect.value;

  formatSelect.innerHTML = '';
  for (const fmt of list) {
    const opt = document.createElement('option');
    opt.value = fmt;
    opt.textContent = fmt.toUpperCase();
    formatSelect.appendChild(opt);
  }

  if (list.includes(previous)) {
    formatSelect.value = previous;
  } else {
    formatSelect.value = isAudio ? 'mp3' : 'mp4';
  }

  videoQualityField.hidden = isAudio;
  audioQualityField.hidden = !isAudio;
}

function setStatus(text, isError = false) {
  statusMsgEl.textContent = text;
  statusMsgEl.classList.toggle('error', isError);
}

function selectItem(item) {
  selectedItem = item;
  if (!item) {
    selectedBannerEl.textContent = 'Ningún medio seleccionado';
    selectedThumbEl.hidden = true;
    selectedThumbEl.removeAttribute('src');
    enqueueBtn.disabled = true;
    renderMediaList();
    return;
  }

  selectedBannerEl.textContent = item.title || item.url;
  if (item.thumbnailUrl) {
    selectedThumbEl.src = item.thumbnailUrl;
    selectedThumbEl.hidden = false;
  } else {
    selectedThumbEl.hidden = true;
    selectedThumbEl.removeAttribute('src');
  }
  enqueueBtn.disabled = false;

  if (item.mediaType === 'audio') {
    typeAudioRadio.checked = true;
    syncFormatOptions(AUDIO_FORMATS.includes(appDefaults.output_format) ? appDefaults.output_format : 'mp3');
  } else {
    typeVideoRadio.checked = true;
    syncFormatOptions(VIDEO_FORMATS.includes(appDefaults.output_format) ? appDefaults.output_format : 'mp4');
  }
  renderMediaList();
}

function renderMediaList() {
  mediaListEl.innerHTML = '';
  const hasItems = mediaItems.length > 0;
  emptyStateEl.hidden = hasItems;
  mediaListEl.hidden = !hasItems;

  for (const item of mediaItems) {
    const li = document.createElement('li');
    li.className = 'media-row';

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'media-item';
    if (selectedItem && selectedItem.id === item.id) {
      btn.classList.add('selected');
    }

    const visual = document.createElement('div');
    visual.className = 'media-visual';

    const badge = document.createElement('span');
    badge.className = 'media-badge';
    badge.textContent = item.formatLabel || (item.mediaType === 'audio' ? 'AUDIO' : 'VIDEO');

    if (item.thumbnailUrl) {
      const thumbImg = document.createElement('img');
      thumbImg.className = 'media-thumb';
      thumbImg.alt = '';
      thumbImg.loading = 'lazy';
      thumbImg.src = item.thumbnailUrl;
      badge.classList.add('overlay');
      thumbImg.addEventListener('error', () => {
        thumbImg.remove();
        badge.classList.remove('overlay');
      });
      visual.appendChild(thumbImg);
    }
    visual.appendChild(badge);

    const info = document.createElement('div');
    info.className = 'media-info';

    const title = document.createElement('span');
    title.className = 'media-title';
    title.textContent = item.title || item.url;

    const sub = document.createElement('span');
    sub.className = 'media-sub';
    const parts = [item.mediaType === 'audio' ? 'Audio' : 'Video'];
    const sizeText = formatBytes(item.sizeBytes);
    if (sizeText) parts.push(sizeText);
    if (item.streamKind === 'platform') parts.push('yt-dlp · HD');
    else if (item.streamKind === 'hls' || item.streamKind === 'dash') parts.push('Stream');
    sub.textContent = parts.join(' · ');

    info.appendChild(title);
    info.appendChild(sub);

    const arrow = document.createElement('span');
    arrow.setAttribute('aria-hidden', 'true');
    arrow.textContent = selectedItem?.id === item.id ? '✓' : '›';

    btn.appendChild(visual);
    btn.appendChild(info);
    btn.appendChild(arrow);
    btn.addEventListener('click', () => selectItem(item));

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'copy-url-btn';
    copyBtn.title = 'Copiar enlace';
    copyBtn.textContent = 'Copiar';
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(item.url);
        setStatus('Enlace copiado al portapapeles.');
      } catch {
        setStatus('No se pudo copiar el enlace.', true);
      }
    });

    li.appendChild(btn);
    li.appendChild(copyBtn);
    mediaListEl.appendChild(li);
  }
}

function renderMutedDomains(domains = []) {
  mutedDomainsList.innerHTML = '';
  if (!Array.isArray(domains) || domains.length === 0) {
    mutedDomainsWrap.hidden = true;
    return;
  }
  mutedDomainsWrap.hidden = false;
  for (const dom of domains) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'muted-chip';
    chip.textContent = `${dom} ×`;
    chip.title = `Reactivar botón flotante en ${dom}`;
    chip.addEventListener('click', async () => {
      await ext.runtime.sendMessage({ type: 'UNIGNORE_DOMAIN', domain: dom });
      const { ignoredDomains = [] } = await localGet({ ignoredDomains: [] });
      renderMutedDomains(ignoredDomains);
    });
    mutedDomainsList.appendChild(chip);
  }
}

async function refreshBridgeStatus() {
  const res = await ext.runtime.sendMessage({ type: 'GET_BRIDGE_STATUS' });
  bridgePill.classList.remove('online', 'offline');
  if (res?.appRunning) {
    bridgePill.classList.add('online');
    const active = res.health?.active || 0;
    bridgeText.textContent = active > 0 ? `Conectada · ${active} act.` : 'Conectada';
  } else if (res?.nativeAvailable) {
    bridgeText.textContent = 'Lista (auto-inicio)';
  } else {
    bridgePill.classList.add('offline');
    bridgeText.textContent = 'Sin puente nativo';
  }

  if (res?.defaults) {
    appDefaults = res.defaults;
    if ([...qualitySelect.options].some((o) => o.value === appDefaults.quality)) {
      qualitySelect.value = appDefaults.quality;
    }
    if ([...audioQualitySelect.options].some((o) => o.value === String(appDefaults.audio_quality))) {
      audioQualitySelect.value = String(appDefaults.audio_quality);
    }
    if ([...segmentsSelect.options].some((o) => o.value === String(appDefaults.segments))) {
      segmentsSelect.value = String(appDefaults.segments);
    }
  }
}

async function loadActiveTabMedia() {
  const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
  activeTab = tab || null;
  if (!activeTab?.id) {
    mediaItems = [];
    selectItem(null);
    return;
  }
  const reply = await ext.runtime.sendMessage({ type: 'GET_TAB_MEDIA', tabId: activeTab.id });
  mediaItems = Array.isArray(reply?.items) ? reply.items : [];
  if (mediaItems.length > 0) {
    selectItem(mediaItems[0]);
  } else {
    selectItem(null);
  }
}

selectedThumbEl.addEventListener('error', () => {
  selectedThumbEl.hidden = true;
  selectedThumbEl.removeAttribute('src');
});

document.addEventListener('DOMContentLoaded', async () => {
  const prefs = await localGet({
    floatingButtonEnabled: true,
    sendCookies: true,
    interceptDownloads: false,
    ignoredDomains: [],
  });
  floatingToggle.checked = prefs.floatingButtonEnabled !== false;
  cookiesToggle.checked = prefs.sendCookies !== false;
  interceptToggle.checked = Boolean(prefs.interceptDownloads);
  renderMutedDomains(prefs.ignoredDomains);

  await refreshBridgeStatus();
  syncFormatOptions(appDefaults.output_format);
  await loadActiveTabMedia();
});

// Live updates while popup stays open
ext.runtime.onMessage.addListener((message) => {
  if (message?.type === 'MEDIA_LIST_UPDATED' && Array.isArray(message.items)) {
    mediaItems = message.items;
    if (selectedItem) {
      const stillExists = mediaItems.find((m) => m.id === selectedItem.id);
      if (stillExists) {
        selectedItem = stillExists;
        renderMediaList();
        return;
      }
    }
    selectItem(mediaItems[0] || null);
  }
});

typeVideoRadio.addEventListener('change', () => syncFormatOptions());
typeAudioRadio.addEventListener('change', () => syncFormatOptions());

floatingToggle.addEventListener('change', async () => {
  await ext.runtime.sendMessage({ type: 'SET_PREFS', floatingButtonEnabled: floatingToggle.checked });
});

cookiesToggle.addEventListener('change', async () => {
  await ext.runtime.sendMessage({ type: 'SET_PREFS', sendCookies: cookiesToggle.checked });
});

interceptToggle.addEventListener('change', async () => {
  await ext.runtime.sendMessage({ type: 'SET_PREFS', interceptDownloads: interceptToggle.checked });
});

focusAppBtn.addEventListener('click', async () => {
  focusAppBtn.disabled = true;
  setStatus('Abriendo YtDownload Pro...');
  const res = await ext.runtime.sendMessage({ type: 'FOCUS_APP' });
  focusAppBtn.disabled = false;
  if (res?.ok) {
    setStatus('YtDownload Pro al frente.');
    await refreshBridgeStatus();
  } else {
    setStatus('No se pudo abrir YtDownload Pro.', true);
  }
});

detectPageBtn.addEventListener('click', async () => {
  setStatus('');
  const reply = await ext.runtime.sendMessage({ type: 'ADD_CURRENT_PAGE' });
  if (reply?.ok) {
    mediaItems = reply.items || [];
    selectItem(reply.selected || mediaItems[0] || null);
  } else {
    setStatus(reply?.error || 'No se pudo capturar esta pestaña.', true);
  }
});

clearListBtn.addEventListener('click', async () => {
  if (!activeTab?.id) return;
  await ext.runtime.sendMessage({ type: 'CLEAR_TAB_MEDIA', tabId: activeTab.id });
  mediaItems = [];
  selectItem(null);
  setStatus('');
});

formEl.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!selectedItem) return;

  enqueueBtn.disabled = true;
  setStatus('Enviando a YtDownload Pro...');

  try {
    const mediaType = getSelectedMediaType();
    const reply = await ext.runtime.sendMessage({
      type: 'ENQUEUE_MEDIA',
      payload: {
        url: selectedItem.url,
        title: selectedItem.title || activeTab?.title || selectedItem.url,
        thumbnail_url: selectedItem.thumbnailUrl || '',
        media_type: mediaType,
        output_format: formatSelect.value,
        quality: mediaType === 'video' ? qualitySelect.value : 'Mejor',
        audio_quality: mediaType === 'audio' ? audioQualitySelect.value : (appDefaults.audio_quality || '192'),
        segments: Number(segmentsSelect.value) || 4,
        is_direct_stream: Boolean(selectedItem.isDirectStream),
        referer: selectedItem.referer || activeTab?.url || '',
        user_agent: navigator.userAgent,
      },
    });

    if (reply?.ok) {
      setStatus(
        reply.launched
          ? 'YtDownload Pro iniciada y descarga agregada a la cola.'
          : '✓ Agregado a la cola de YtDownload Pro.'
      );
      await refreshBridgeStatus();
    } else {
      setStatus(reply?.error || 'No se pudo enviar la descarga.', true);
    }
  } catch (err) {
    setStatus(err?.message || 'Error inesperado al conectar.', true);
  } finally {
    enqueueBtn.disabled = false;
  }
});
