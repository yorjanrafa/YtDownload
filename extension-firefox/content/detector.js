/**
 * Content script: detects playing/loaded video & audio elements and renders a subtle
 * XDM-style Shadow DOM floating pill + inline quick-selector when enabled.
 */

(() => {
  'use strict';

  const ext = globalThis.browser ?? globalThis.chrome;
  const HOST_ID = 'ytdownload-pro-floating-host';

  const VIDEO_FORMATS = ['mp4', 'mkv', 'webm'];
  const AUDIO_FORMATS = ['mp3', 'm4a', 'flac', 'opus', 'wav'];
  const QUALITIES = ['Mejor', '2160p', '1440p', '1080p', '720p', '480p', '360p'];
  const SEGMENTS = [1, 2, 4, 8, 16];

  let floatingEnabled = true;
  let dismissedForUrl = '';
  let lastUrl = location.href;
  let detectedItems = [];
  let activeMediaEl = null;
  let panelOpen = false;
  let defaults = {
    media_type: 'video',
    output_format: 'mp4',
    quality: 'Mejor',
    segments: 4,
  };

  let hostEl = null;
  let shadow = null;
  let wrapperEl = null;
  let pillBtn = null;
  let panelEl = null;
  let rafPending = false;

  function sendRuntime(msg) {
    return new Promise((resolve) => {
      try {
        const res = ext.runtime.sendMessage(msg, (reply) => {
          if (ext.runtime?.lastError) {
            resolve(null);
            return;
          }
          resolve(reply || null);
        });
        if (res && typeof res.then === 'function') {
          res.then(resolve, () => resolve(null));
        }
      } catch {
        resolve(null);
      }
    });
  }

  function findBestMediaElement() {
    const videos = Array.from(document.querySelectorAll('video'));
    const playingVideo = videos.find((v) => !v.paused && !v.ended && v.readyState >= 2);
    if (playingVideo) return { el: playingVideo, kind: 'video' };

    let bestVideo = null;
    let bestArea = 0;
    for (const v of videos) {
      const rect = v.getBoundingClientRect();
      const area = rect.width * rect.height;
      if (rect.width >= 200 && rect.height >= 120 && area > bestArea) {
        bestArea = area;
        bestVideo = v;
      }
    }
    if (bestVideo) return { el: bestVideo, kind: 'video' };

    const audios = Array.from(document.querySelectorAll('audio'));
    const playingAudio = audios.find((a) => !a.paused && !a.ended);
    if (playingAudio) return { el: playingAudio, kind: 'audio' };
    if (audios.length > 0) return { el: audios[0], kind: 'audio' };

    return null;
  }

  function ensureShadowUi() {
    if (hostEl && document.documentElement.contains(hostEl)) return;

    hostEl = document.createElement('div');
    hostEl.id = HOST_ID;
    hostEl.style.cssText = 'all: initial; position: fixed; z-index: 2147483647; pointer-events: none;';
    shadow = hostEl.attachShadow({ mode: 'open' });

    const style = document.createElement('style');
    style.textContent = `
      :host {
        color-scheme: light dark;
        font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      }
      .wrap {
        position: fixed;
        display: none;
        flex-direction: column;
        align-items: flex-end;
        gap: 8px;
        pointer-events: none;
      }
      .wrap.visible {
        display: flex;
      }
      .pill-row {
        display: inline-flex;
        align-items: center;
        background: rgba(15, 17, 23, 0.88);
        color: #f9fafb;
        border: 1px solid rgba(16, 185, 129, 0.55);
        border-radius: 999px;
        box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
        backdrop-filter: blur(8px);
        overflow: hidden;
        pointer-events: auto;
      }
      .pill-btn {
        appearance: none;
        border: 0;
        background: transparent;
        color: #f9fafb;
        font: 600 12px/1 system-ui, sans-serif;
        padding: 7px 10px 7px 12px;
        display: inline-flex;
        align-items: center;
        gap: 6px;
        cursor: pointer;
      }
      .pill-btn:hover {
        background: rgba(16, 185, 129, 0.22);
      }
      .pill-dot {
        width: 8px;
        height: 8px;
        border-radius: 50%;
        background: #10b981;
      }
      .pill-close {
        appearance: none;
        border: 0;
        border-left: 1px solid rgba(255, 255, 255, 0.14);
        background: transparent;
        color: #9ca3af;
        font: 600 13px/1 system-ui, sans-serif;
        padding: 7px 9px;
        cursor: pointer;
      }
      .pill-close:hover {
        color: #ffffff;
        background: rgba(255, 255, 255, 0.1);
      }
      .panel {
        width: 268px;
        background: #151922;
        color: #f3f4f6;
        border: 1px solid #2a3244;
        border-radius: 12px;
        padding: 12px;
        box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
        pointer-events: auto;
        display: none;
        flex-direction: column;
        gap: 9px;
        font-size: 12px;
      }
      .panel.open {
        display: flex;
      }
      .panel-title {
        font-weight: 700;
        font-size: 12px;
        color: #f9fafb;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .row {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 8px;
      }
      label {
        display: flex;
        flex-direction: column;
        gap: 3px;
        color: #9ca3af;
        font-size: 11px;
        font-weight: 600;
      }
      select {
        background: #1e2430;
        color: #f3f4f6;
        border: 1px solid #333f54;
        border-radius: 6px;
        padding: 5px 6px;
        font: 500 12px system-ui, sans-serif;
      }
      select:disabled {
        opacity: 0.45;
      }
      .send-btn {
        appearance: none;
        border: 0;
        border-radius: 8px;
        background: #10b981;
        color: #06281e;
        font: 700 12px system-ui, sans-serif;
        padding: 8px 10px;
        cursor: pointer;
      }
      .send-btn:hover:not(:disabled) {
        background: #34d399;
      }
      .send-btn:disabled {
        opacity: 0.6;
        cursor: wait;
      }
      .status {
        font-size: 11px;
        color: #34d399;
        min-height: 14px;
      }
      .status.err {
        color: #f87171;
      }
    `;

    wrapperEl = document.createElement('div');
    wrapperEl.className = 'wrap';

    const pillRow = document.createElement('div');
    pillRow.className = 'pill-row';

    pillBtn = document.createElement('button');
    pillBtn.type = 'button';
    pillBtn.className = 'pill-btn';
    pillBtn.innerHTML = '<span class="pill-dot"></span><span>Descargar</span>';

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'pill-close';
    closeBtn.title = 'Ocultar en esta página';
    closeBtn.textContent = '×';

    pillRow.appendChild(pillBtn);
    pillRow.appendChild(closeBtn);

    panelEl = document.createElement('div');
    panelEl.className = 'panel';
    panelEl.innerHTML = `
      <div class="panel-title" id="ytdl-title">Video detectado</div>
      <div class="row">
        <label>Tipo
          <select id="ytdl-type">
            <option value="video">Video</option>
            <option value="audio">Audio</option>
          </select>
        </label>
        <label>Formato
          <select id="ytdl-format"></select>
        </label>
      </div>
      <div class="row">
        <label>Calidad
          <select id="ytdl-quality"></select>
        </label>
        <label>Segmentos
          <select id="ytdl-segments"></select>
        </label>
      </div>
      <button type="button" class="send-btn" id="ytdl-send">Enviar a YtDownload Pro</button>
      <div class="status" id="ytdl-status" role="status"></div>
    `;

    wrapperEl.appendChild(pillRow);
    wrapperEl.appendChild(panelEl);
    shadow.appendChild(style);
    shadow.appendChild(wrapperEl);
    (document.body || document.documentElement).appendChild(hostEl);

    const typeSel = shadow.getElementById('ytdl-type');
    const fmtSel = shadow.getElementById('ytdl-format');
    const qualSel = shadow.getElementById('ytdl-quality');
    const segSel = shadow.getElementById('ytdl-segments');
    const sendBtn = shadow.getElementById('ytdl-send');
    const statusEl = shadow.getElementById('ytdl-status');

    for (const q of QUALITIES) {
      const opt = document.createElement('option');
      opt.value = q;
      opt.textContent = q;
      qualSel.appendChild(opt);
    }
    for (const s of SEGMENTS) {
      const opt = document.createElement('option');
      opt.value = String(s);
      opt.textContent = `${s} seg`;
      segSel.appendChild(opt);
    }

    const syncFormats = () => {
      const isAudio = typeSel.value === 'audio';
      const list = isAudio ? AUDIO_FORMATS : VIDEO_FORMATS;
      const prev = fmtSel.value;
      fmtSel.innerHTML = '';
      for (const f of list) {
        const opt = document.createElement('option');
        opt.value = f;
        opt.textContent = f.toUpperCase();
        fmtSel.appendChild(opt);
      }
      if (list.includes(prev)) {
        fmtSel.value = prev;
      } else if (isAudio) {
        fmtSel.value = AUDIO_FORMATS.includes(defaults.output_format) ? defaults.output_format : 'mp3';
      } else {
        fmtSel.value = VIDEO_FORMATS.includes(defaults.output_format) ? defaults.output_format : 'mp4';
      }
      qualSel.disabled = isAudio;
    };

    typeSel.addEventListener('change', syncFormats);

    pillBtn.addEventListener('click', async () => {
      panelOpen = !panelOpen;
      panelEl.classList.toggle('open', panelOpen);
      if (panelOpen) {
        statusEl.textContent = '';
        statusEl.className = 'status';
        const statusRes = await sendRuntime({ type: 'GET_BRIDGE_STATUS' });
        if (statusRes?.defaults) {
          defaults = statusRes.defaults;
        }
        const primary = pickPrimaryItem();
        shadow.getElementById('ytdl-title').textContent = primary?.title || document.title || location.href;
        typeSel.value = primary?.mediaType === 'audio' ? 'audio' : (defaults.media_type || 'video');
        syncFormats();
        qualSel.value = QUALITIES.includes(defaults.quality) ? defaults.quality : 'Mejor';
        segSel.value = String(SEGMENTS.includes(defaults.segments) ? defaults.segments : 4);
      }
    });

    closeBtn.addEventListener('click', () => {
      dismissedForUrl = location.href;
      panelOpen = false;
      panelEl.classList.remove('open');
      wrapperEl.classList.remove('visible');
    });

    sendBtn.addEventListener('click', async () => {
      const primary = pickPrimaryItem();
      const targetUrl = primary?.url || location.href;
      sendBtn.disabled = true;
      statusEl.className = 'status';
      statusEl.textContent = 'Enviando a YtDownload Pro...';

      const reply = await sendRuntime({
        type: 'ENQUEUE_MEDIA',
        payload: {
          url: targetUrl,
          title: primary?.title || document.title || targetUrl,
          media_type: typeSel.value,
          output_format: fmtSel.value,
          quality: qualSel.value,
          segments: Number(segSel.value) || 4,
          is_direct_stream: Boolean(primary?.isDirectStream),
          referer: primary?.referer || location.href,
          user_agent: navigator.userAgent,
        },
      });

      sendBtn.disabled = false;
      if (reply?.ok) {
        statusEl.textContent = reply.launched
          ? 'YtDownload Pro iniciada y descarga encolada.'
          : 'Agregado a la cola de YtDownload Pro.';
      } else {
        statusEl.className = 'status err';
        statusEl.textContent = reply?.error || 'No se pudo conectar con YtDownload Pro.';
      }
    });
  }

  function pickPrimaryItem() {
    if (detectedItems.length > 0) return detectedItems[0];
    if (activeMediaEl?.el?.currentSrc && !activeMediaEl.el.currentSrc.startsWith('blob:')) {
      return {
        url: activeMediaEl.el.currentSrc,
        title: document.title || 'Media',
        mediaType: activeMediaEl.kind,
        isDirectStream: true,
        referer: location.href,
      };
    }
    return {
      url: location.href,
      title: document.title || location.href,
      mediaType: activeMediaEl?.kind || 'video',
      isDirectStream: false,
      referer: location.href,
    };
  }

  function updatePosition() {
    rafPending = false;
    if (!wrapperEl) return;

    if (!floatingEnabled || dismissedForUrl === location.href || document.fullscreenElement) {
      wrapperEl.classList.remove('visible');
      return;
    }

    const found = findBestMediaElement();
    activeMediaEl = found;

    if (!found && detectedItems.length === 0) {
      wrapperEl.classList.remove('visible');
      return;
    }

    wrapperEl.classList.add('visible');

    if (found && found.kind === 'video') {
      const rect = found.el.getBoundingClientRect();
      const inView =
        rect.width >= 200 &&
        rect.height >= 120 &&
        rect.bottom > 40 &&
        rect.top < window.innerHeight - 20;
      if (inView) {
        const right = Math.max(12, window.innerWidth - rect.right + 12);
        const top = Math.max(12, rect.top + 12);
        wrapperEl.style.top = `${top}px`;
        wrapperEl.style.right = `${right}px`;
        wrapperEl.style.bottom = 'auto';
        return;
      }
    }

    // Audio-only or scrolled player fallback: bottom-right subtle dock
    wrapperEl.style.top = 'auto';
    wrapperEl.style.bottom = '18px';
    wrapperEl.style.right = '18px';
  }

  function scheduleUpdate() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(updatePosition);
  }

  function notifyDomMedia(el) {
    if (!el) return;
    const kind = el.tagName.toLowerCase() === 'audio' ? 'audio' : 'video';
    const src = el.currentSrc || el.src || '';
    sendRuntime({ type: 'DOM_MEDIA_SIGNAL', kind, src }).then((res) => {
      if (res?.items) {
        detectedItems = res.items;
      }
      scheduleUpdate();
    });
  }

  function attachMediaListeners(root = document) {
    const elements = root.querySelectorAll ? root.querySelectorAll('video, audio') : [];
    for (const el of elements) {
      if (el.dataset.ytdlHooked) continue;
      el.dataset.ytdlHooked = '1';
      el.addEventListener('play', () => notifyDomMedia(el), { passive: true });
      el.addEventListener('loadedmetadata', () => notifyDomMedia(el), { passive: true });
      el.addEventListener('pause', scheduleUpdate, { passive: true });
    }
  }

  async function init() {
    ensureShadowUi();

    try {
      const stored = await ext.storage.local.get({ floatingButtonEnabled: true });
      floatingEnabled = stored.floatingButtonEnabled !== false;
    } catch {
      floatingEnabled = true;
    }

    attachMediaListeners(document);
    const initial = await sendRuntime({ type: 'GET_TAB_MEDIA' });
    if (initial?.items) detectedItems = initial.items;

    const currentBest = findBestMediaElement();
    if (currentBest) notifyDomMedia(currentBest.el);
    scheduleUpdate();

    const observer = new MutationObserver(() => {
      if (location.href !== lastUrl) {
        lastUrl = location.href;
        dismissedForUrl = '';
        panelOpen = false;
        panelEl?.classList.remove('open');
        detectedItems = [];
      }
      attachMediaListeners(document);
      scheduleUpdate();
    });
    if (document.body) {
      observer.observe(document.body, { childList: true, subtree: true });
    }

    window.addEventListener('scroll', scheduleUpdate, { passive: true });
    window.addEventListener('resize', scheduleUpdate, { passive: true });
    document.addEventListener('fullscreenchange', scheduleUpdate, { passive: true });
    window.addEventListener('yt-navigate-finish', () => {
      dismissedForUrl = '';
      setTimeout(() => {
        attachMediaListeners(document);
        const best = findBestMediaElement();
        if (best) notifyDomMedia(best.el);
        scheduleUpdate();
      }, 400);
    });

    ext.runtime.onMessage.addListener((message) => {
      if (message?.type === 'MEDIA_LIST_UPDATED') {
        detectedItems = Array.isArray(message.items) ? message.items : [];
        scheduleUpdate();
      }
    });

    ext.storage.onChanged.addListener((changes, areaName) => {
      if (areaName === 'local' && changes.floatingButtonEnabled) {
        floatingEnabled = changes.floatingButtonEnabled.newValue !== false;
        scheduleUpdate();
      }
    });
  }

  init();
})();
