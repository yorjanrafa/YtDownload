/**
 * Extension popup logic: fetches detected tab media, syncs defaults with YtDownload Pro,
 * renders clean selectable cards, and dispatches downloads via Local HTTP or Native Messaging.
 */

import { ext, localGet, localSet } from '../shared/compat.js';
import { formatBytes } from '../shared/media-rules.js';

const VIDEO_FORMATS = ['mp4', 'mkv', 'webm'];
const AUDIO_FORMATS = ['mp3', 'm4a', 'flac', 'opus', 'wav'];

const bridgePill = document.getElementById('bridge-pill');
const bridgeText = document.getElementById('bridge-text');
const mediaListEl = document.getElementById('media-list');
const emptyStateEl = document.getElementById('empty-state');
const selectedBannerEl = document.getElementById('selected-label');
const detectPageBtn = document.getElementById('detect-page-btn');
const clearListBtn = document.getElementById('clear-list-btn');
const formEl = document.getElementById('download-form');
const typeVideoRadio = document.getElementById('type-video');
const typeAudioRadio = document.getElementById('type-audio');
const formatSelect = document.getElementById('format-select');
const qualitySelect = document.getElementById('quality-select');
const segmentsSelect = document.getElementById('segments-select');
const floatingToggle = document.getElementById('floating-toggle');
const enqueueBtn = document.getElementById('enqueue-btn');
const statusMsgEl = document.getElementById('status-msg');

let activeTab = null;
let mediaItems = [];
let selectedItem = null;
let appDefaults = {
  media_type: 'video',
  output_format: 'mp4',
  quality: 'Mejor',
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
  qualitySelect.disabled = isAudio;
}

function setStatus(text, isError = false) {
  statusMsgEl.textContent = text;
  statusMsgEl.classList.toggle('error', isError);
}

function selectItem(item) {
  selectedItem = item;
  if (!item) {
    selectedBannerEl.textContent = 'Ningún medio seleccionado';
    enqueueBtn.disabled = true;
    renderMediaList();
    return;
  }

  selectedBannerEl.textContent = item.title || item.url;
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
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'media-item';
    if (selectedItem && selectedItem.id === item.id) {
      btn.classList.add('selected');
    }

    const badge = document.createElement('span');
    badge.className = 'media-badge';
    badge.textContent = item.formatLabel || (item.mediaType === 'audio' ? 'AUDIO' : 'VIDEO');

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

    btn.appendChild(badge);
    btn.appendChild(info);
    btn.appendChild(arrow);
    btn.addEventListener('click', () => selectItem(item));

    li.appendChild(btn);
    mediaListEl.appendChild(li);
  }
}

async function refreshBridgeStatus() {
  const res = await ext.runtime.sendMessage({ type: 'GET_BRIDGE_STATUS' });
  bridgePill.classList.remove('online', 'offline');
  if (res?.appRunning) {
    bridgePill.classList.add('online');
    bridgeText.textContent = 'App conectada';
  } else if (res?.nativeAvailable) {
    bridgeText.textContent = 'App lista (auto-inicio)';
  } else {
    bridgePill.classList.add('offline');
    bridgeText.textContent = 'Sin puente nativo';
  }

  if (res?.defaults) {
    appDefaults = res.defaults;
    if ([...qualitySelect.options].some((o) => o.value === appDefaults.quality)) {
      qualitySelect.value = appDefaults.quality;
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

document.addEventListener('DOMContentLoaded', async () => {
  const { floatingButtonEnabled = true } = await localGet({ floatingButtonEnabled: true });
  floatingToggle.checked = floatingButtonEnabled !== false;

  await refreshBridgeStatus();
  syncFormatOptions(appDefaults.output_format);
  await loadActiveTabMedia();
});

typeVideoRadio.addEventListener('change', () => syncFormatOptions());
typeAudioRadio.addEventListener('change', () => syncFormatOptions());

floatingToggle.addEventListener('change', async () => {
  const enabled = floatingToggle.checked;
  await localSet({ floatingButtonEnabled: enabled });
  await ext.runtime.sendMessage({ type: 'SET_FLOATING_PREF', enabled });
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
    const reply = await ext.runtime.sendMessage({
      type: 'ENQUEUE_MEDIA',
      payload: {
        url: selectedItem.url,
        title: selectedItem.title || activeTab?.title || selectedItem.url,
        media_type: getSelectedMediaType(),
        output_format: formatSelect.value,
        quality: qualitySelect.value,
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
