/**
 * Content script (runs in all_frames): detects playing/loaded <video> and <audio>,
 * tracks player size with ResizeObserver, supports per-site muting, and renders
 * a subtle light/dark Shadow DOM floating pill + inline selector + toast notifications.
 */

(() => {
  'use strict';

  const ext = globalThis.browser ?? globalThis.chrome;
  const HOST_ID = 'ytdownload-pro-floating-host';
  const IS_TOP_FRAME = window === window.top;

  const VIDEO_FORMATS = ['mp4', 'mkv', 'webm'];
  const AUDIO_FORMATS = ['mp3', 'm4a', 'flac', 'opus', 'wav'];
  const QUALITIES = ['Mejor', '2160p', '1440p', '1080p', '720p', '480p', '360p'];
  const AUDIO_QUALITIES = ['Original', '320', '256', '192', '128'];
  const SEGMENTS = [1, 2, 4, 8, 16];

  let floatingEnabled = true;
  let ignoredDomains = [];
  let dismissedForUrl = '';
  let lastUrl = location.href;
  let detectedItems = [];
  let activeMediaEl = null;
  let observedVideoEl = null;
  let resizeObserver = null;
  let panelOpen = false;
  let toastTimer = null;
  let defaults = {
    media_type: 'video',
    output_format: 'mp4',
    quality: 'Mejor',
    audio_quality: '192',
    segments: 4,
  };

  let hostEl = null;
  let shadow = null;
  let wrapperEl = null;
  let pillBtn = null;
  let panelEl = null;
  let toastEl = null;
  let rafPending = false;

  function isHostMuted() {
    const host = (location.hostname || '').toLowerCase();
    return ignoredDomains.some((dom) => {
      const d = String(dom || '').toLowerCase().trim();
      return d && (host === d || host.endsWith(`.${d}`));
    });
  }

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

  function syncObservedVideo(el) {
    if (typeof ResizeObserver === 'undefined') return;
    if (!resizeObserver) {
      resizeObserver = new ResizeObserver(scheduleUpdate);
    }
    if (observedVideoEl !== el) {
      if (observedVideoEl) resizeObserver.unobserve(observedVideoEl);
      observedVideoEl = el || null;
      if (observedVideoEl) resizeObserver.observe(observedVideoEl);
    }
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
        --bg-panel: light-dark(#ffffff, #151922);
        --bg-input: light-dark(#eef2f6, #1e2430);
        --border: light-dark(#d4dbe5, #2a3244);
        --text: light-dark(#111827, #f3f4f6);
        --muted: light-dark(#4b5563, #9ca3af);
        --accent: light-dark(#059669, #10b981);
        --accent-hover: light-dark(#047857, #34d399);
        font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      }
      @media (prefers-color-scheme: dark) {
        :host {
          --bg-panel: #151922;
          --bg-input: #1e2430;
          --border: #2a3244;
          --text: #f3f4f6;
          --muted: #9ca3af;
          --accent: #10b981;
          --accent-hover: #34d399;
        }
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
        background: rgba(15, 17, 23, 0.9);
        color: #f9fafb;
        border: 1px solid rgba(16, 185, 129, 0.6);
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
        width: 274px;
        background: var(--bg-panel);
        color: var(--text);
        border: 1px solid var(--border);
        border-radius: 12px;
        padding: 12px;
        box-shadow: 0 12px 32px rgba(0, 0, 0, 0.38);
        pointer-events: auto;
        display: none;
        flex-direction: column;
        gap: 9px;
        font-size: 12px;
      }
      .panel.open {
        display: flex;
      }
      .panel-hdr {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
      }
      .panel-title-wrap {
        display: flex;
        align-items: center;
        gap: 7px;
        min-width: 0;
        flex: 1;
      }
      .panel-thumb {
        width: 40px;
        height: 23px;
        border-radius: 4px;
        object-fit: cover;
        flex-shrink: 0;
        background: var(--bg-input);
      }
      .panel-title {
        font-weight: 700;
        font-size: 12px;
        color: var(--text);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .mute-btn {
        appearance: none;
        border: 1px solid var(--border);
        background: var(--bg-input);
        color: var(--muted);
        border-radius: 5px;
        font: 600 10px/1 system-ui, sans-serif;
        padding: 4px 6px;
        cursor: pointer;
        white-space: nowrap;
      }
      .mute-btn:hover {
        color: var(--text);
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
        color: var(--muted);
        font-size: 11px;
        font-weight: 600;
      }
      select {
        background: var(--bg-input);
        color: var(--text);
        border: 1px solid var(--border);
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
        background: var(--accent);
        color: #ffffff;
        font: 700 12px system-ui, sans-serif;
        padding: 8px 10px;
        cursor: pointer;
      }
      .send-btn:hover:not(:disabled) {
        background: var(--accent-hover);
      }
      .send-btn:disabled {
        opacity: 0.6;
        cursor: wait;
      }
      .status {
        font-size: 11px;
        color: var(--accent);
        min-height: 14px;
      }
      .status.err {
        color: #ef4444;
      }
      .toast {
        position: fixed;
        bottom: 20px;
        right: 20px;
        background: #151922;
        color: #f3f4f6;
        border: 1px solid #10b981;
        border-radius: 9px;
        padding: 9px 13px;
        font: 600 12px system-ui, sans-serif;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
        display: none;
        pointer-events: auto;
      }
      .toast.show {
        display: block;
      }
      .toast.err {
        border-color: #ef4444;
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
      <div class="panel-hdr">
        <div class="panel-title-wrap">
          <img class="panel-thumb" id="ytdl-thumb" alt="" hidden>
          <div class="panel-title" id="ytdl-title">Video detectado</div>
        </div>
        <button type="button" class="mute-btn" id="ytdl-mute" title="No mostrar en este sitio">Silenciar sitio</button>
      </div>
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
        <label id="ytdl-qual-label">Calidad
          <select id="ytdl-quality"></select>
        </label>
        <label>Segmentos
          <select id="ytdl-segments"></select>
        </label>
      </div>
      <button type="button" class="send-btn" id="ytdl-send">Enviar a YtDownload Pro</button>
      <div class="status" id="ytdl-status" role="status"></div>
    `;

    toastEl = document.createElement('div');
    toastEl.className = 'toast';
    toastEl.setAttribute('role', 'status');

    wrapperEl.appendChild(pillRow);
    wrapperEl.appendChild(panelEl);
    shadow.appendChild(style);
    shadow.appendChild(wrapperEl);
    shadow.appendChild(toastEl);
    (document.body || document.documentElement).appendChild(hostEl);

    const typeSel = shadow.getElementById('ytdl-type');
    const fmtSel = shadow.getElementById('ytdl-format');
    const qualSel = shadow.getElementById('ytdl-quality');
    const segSel = shadow.getElementById('ytdl-segments');
    const sendBtn = shadow.getElementById('ytdl-send');
    const muteBtn = shadow.getElementById('ytdl-mute');
    const statusEl = shadow.getElementById('ytdl-status');
    const panelThumbEl = shadow.getElementById('ytdl-thumb');
    panelThumbEl.addEventListener('error', () => {
      panelThumbEl.hidden = true;
      panelThumbEl.removeAttribute('src');
    });

    for (const s of SEGMENTS) {
      const opt = document.createElement('option');
      opt.value = String(s);
      opt.textContent = `${s} seg`;
      segSel.appendChild(opt);
    }

    const syncFormatsAndQuality = () => {
      const isAudio = typeSel.value === 'audio';
      const list = isAudio ? AUDIO_FORMATS : VIDEO_FORMATS;
      const prevFmt = fmtSel.value;
      fmtSel.innerHTML = '';
      for (const f of list) {
        const opt = document.createElement('option');
        opt.value = f;
        opt.textContent = f.toUpperCase();
        fmtSel.appendChild(opt);
      }
      if (list.includes(prevFmt)) {
        fmtSel.value = prevFmt;
      } else {
        fmtSel.value = isAudio ? 'mp3' : 'mp4';
      }

      qualSel.innerHTML = '';
      if (isAudio) {
        for (const aq of AUDIO_QUALITIES) {
          const opt = document.createElement('option');
          opt.value = aq;
          opt.textContent = aq === 'Original' ? 'Original' : `${aq} kbps`;
          qualSel.appendChild(opt);
        }
        qualSel.value = AUDIO_QUALITIES.includes(defaults.audio_quality) ? defaults.audio_quality : '192';
      } else {
        for (const q of QUALITIES) {
          const opt = document.createElement('option');
          opt.value = q;
          opt.textContent = q;
          qualSel.appendChild(opt);
        }
        qualSel.value = QUALITIES.includes(defaults.quality) ? defaults.quality : 'Mejor';
      }
    };

    typeSel.addEventListener('change', syncFormatsAndQuality);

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
        const thumbSrc = resolveBestThumbnail(activeMediaEl?.el, primary);
        if (thumbSrc) {
          panelThumbEl.src = thumbSrc;
          panelThumbEl.hidden = false;
        } else {
          panelThumbEl.hidden = true;
          panelThumbEl.removeAttribute('src');
        }
        typeSel.value = primary?.mediaType === 'audio' ? 'audio' : (defaults.media_type || 'video');
        syncFormatsAndQuality();
        segSel.value = String(SEGMENTS.includes(defaults.segments) ? defaults.segments : 4);
      }
    });

    closeBtn.addEventListener('click', () => {
      dismissedForUrl = location.href;
      panelOpen = false;
      panelEl.classList.remove('open');
      wrapperEl.classList.remove('visible');
    });

    muteBtn.addEventListener('click', async () => {
      const domain = (location.hostname || '').toLowerCase();
      if (domain) {
        await sendRuntime({ type: 'IGNORE_DOMAIN', domain });
        if (!ignoredDomains.includes(domain)) ignoredDomains.push(domain);
      }
      panelOpen = false;
      panelEl.classList.remove('open');
      wrapperEl.classList.remove('visible');
    });

    sendBtn.addEventListener('click', async () => {
      const primary = pickPrimaryItem();
      const targetUrl = primary?.url || location.href;
      const thumbSrc = resolveBestThumbnail(activeMediaEl?.el, primary);
      const isAudio = typeSel.value === 'audio';
      sendBtn.disabled = true;
      statusEl.className = 'status';
      statusEl.textContent = 'Enviando a YtDownload Pro...';

      const reply = await sendRuntime({
        type: 'ENQUEUE_MEDIA',
        payload: {
          url: targetUrl,
          title: primary?.title || document.title || targetUrl,
          thumbnail_url: thumbSrc,
          media_type: typeSel.value,
          output_format: fmtSel.value,
          quality: isAudio ? 'Mejor' : qualSel.value,
          audio_quality: isAudio ? qualSel.value : (defaults.audio_quality || '192'),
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
          : '✓ Agregado a la cola de YtDownload Pro.';
      } else {
        statusEl.className = 'status err';
        statusEl.textContent = reply?.error || 'No se pudo conectar con YtDownload Pro.';
      }
    });
  }

  function displayToast(message, isError = false) {
    if (!IS_TOP_FRAME) return;
    ensureShadowUi();
    toastEl.textContent = message;
    toastEl.classList.toggle('err', Boolean(isError));
    toastEl.classList.add('show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastEl?.classList.remove('show');
    }, 3200);
  }

  function isGenericName(rawName) {
    const text = String(rawName || '').trim();
    if (!text || /^https?:\/\//i.test(text)) return true;
    const stem = text
      .replace(/\.(m3u8|mpd|mp4|mkv|webm|mov|m4v|flv|mp3|m4a|aac|flac|ogg|opus|wav|ts|m4s)$/i, '')
      .trim()
      .toLowerCase();
    if (!stem || stem.length <= 2) return true;
    return /^(master|index|playlist|manifest|chunklist|prog_index|stream|video|audio|media|player|embed|playback|videoplayback|hls|dash|live|feed|download|file|untitled|source|main|watch|video player)$/i.test(
      stem
    ) ||
      /^(chunklist|prog_index|playlist|manifest|index|master|stream|video|audio|seg|segment|chunk|part|frag|init)[_-][a-z0-9]{1,14}$/i.test(
        stem
      ) ||
      /^\d{3,4}p?(_\d+k.*)?$/i.test(stem) ||
      /^\d+$/.test(stem) ||
      /^[a-f0-9]{16,}$/i.test(stem);
  }

  function getBestPageTitle() {
    const ogTitle = document.querySelector('meta[property="og:title"]')?.getAttribute('content') || '';
    const metaTitle = document.querySelector('meta[name="title"]')?.getAttribute('content') || '';
    const candidates = IS_TOP_FRAME ? [document.title, ogTitle, metaTitle] : [ogTitle, metaTitle, document.title];
    for (const c of candidates) {
      const cleaned = String(c || '').replace(/\s+/g, ' ').trim();
      if (cleaned && !isGenericName(cleaned)) {
        return cleaned;
      }
    }
    return '';
  }

  function resolveAbsoluteHttpUrl(raw) {
    const val = String(raw || '').trim();
    if (!val || val.startsWith('blob:') || val.startsWith('data:')) return '';
    try {
      const resolved = new URL(val, location.href).href;
      return /^https?:\/\//i.test(resolved) ? resolved : '';
    } catch {
      return '';
    }
  }

  function deriveYouTubeThumb(rawUrl) {
    try {
      const u = new URL(rawUrl);
      const host = u.hostname.toLowerCase().replace(/^www\./, '').replace(/^m\./, '');
      if (host === 'youtu.be') {
        const seg = u.pathname.split('/').filter(Boolean)[0] || '';
        if (/^[a-zA-Z0-9_-]{11}$/.test(seg)) return `https://i.ytimg.com/vi/${seg}/hqdefault.jpg`;
      } else if (host === 'youtube.com' || host === 'music.youtube.com') {
        const v = u.searchParams.get('v') || '';
        if (/^[a-zA-Z0-9_-]{11}$/.test(v)) return `https://i.ytimg.com/vi/${v}/hqdefault.jpg`;
        const parts = u.pathname.split('/').filter(Boolean);
        if (parts.length >= 2 && ['shorts', 'live', 'embed'].includes(parts[0]) && /^[a-zA-Z0-9_-]{11}$/.test(parts[1])) {
          return `https://i.ytimg.com/vi/${parts[1]}/hqdefault.jpg`;
        }
      }
    } catch {
      return '';
    }
    return '';
  }

  function extractPageMetaThumbnail() {
    const ytThumb = deriveYouTubeThumb(location.href);
    if (ytThumb) return ytThumb;

    const selectors = [
      'meta[property="og:image:secure_url"]',
      'meta[property="og:image"]',
      'meta[name="twitter:image"]',
      'meta[itemprop="thumbnailUrl"]',
      'link[rel="image_src"]',
    ];
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      const raw = el?.getAttribute('content') || el?.getAttribute('href') || '';
      const resolved = resolveAbsoluteHttpUrl(raw);
      if (resolved) return resolved;
    }
    return '';
  }

  function captureVideoFrameThumbnail(videoEl) {
    if (!videoEl || videoEl.tagName?.toLowerCase() !== 'video') return '';
    if (videoEl.readyState < 2 || !videoEl.videoWidth || !videoEl.videoHeight) return '';
    try {
      const canvas = document.createElement('canvas');
      canvas.width = 160;
      canvas.height = 90;
      const ctx = canvas.getContext('2d');
      if (!ctx) return '';
      ctx.drawImage(videoEl, 0, 0, canvas.width, canvas.height);
      const dataUrl = canvas.toDataURL('image/jpeg', 0.72);
      return dataUrl && dataUrl.length <= 45000 ? dataUrl : '';
    } catch {
      return '';
    }
  }

  function resolveBestThumbnail(mediaEl, primaryItem = null) {
    const yt = deriveYouTubeThumb(location.href);
    if (yt) return yt;
    const poster = resolveAbsoluteHttpUrl(mediaEl?.poster || '');
    if (poster) return poster;
    const primaryThumb = String(primaryItem?.thumbnailUrl || '').trim();
    if (primaryThumb) return primaryThumb;
    const metaThumb = extractPageMetaThumbnail();
    if (metaThumb) return metaThumb;
    return captureVideoFrameThumbnail(mediaEl);
  }

  function pickPrimaryItem() {
    const pageTitle = getBestPageTitle();
    if (activeMediaEl?.el?.currentSrc && !activeMediaEl.el.currentSrc.startsWith('blob:')) {
      const src = activeMediaEl.el.currentSrc;
      const fallback = pageTitle || src;
      return {
        url: src,
        title: fallback,
        mediaType: activeMediaEl.kind,
        thumbnailUrl: resolveBestThumbnail(activeMediaEl.el),
        isDirectStream: true,
        referer: location.href,
      };
    }
    if (detectedItems.length > 0) {
      const first = detectedItems[0];
      const thumb = first.thumbnailUrl || resolveBestThumbnail(activeMediaEl?.el, first);
      return {
        ...first,
        title: pageTitle && isGenericName(first.title) ? pageTitle : first.title,
        thumbnailUrl: thumb,
      };
    }
    return {
      url: location.href,
      title: pageTitle || document.title || location.href,
      mediaType: activeMediaEl?.kind || 'video',
      thumbnailUrl: resolveBestThumbnail(activeMediaEl?.el),
      isDirectStream: false,
      referer: location.href,
    };
  }

  function updatePosition() {
    rafPending = false;
    if (!wrapperEl) return;

    if (!floatingEnabled || isHostMuted() || dismissedForUrl === location.href || document.fullscreenElement) {
      wrapperEl.classList.remove('visible');
      return;
    }

    const found = findBestMediaElement();
    activeMediaEl = found;
    syncObservedVideo(found?.kind === 'video' ? found.el : null);

    // Sub-frames only show floating button when an actual visible video/playing audio lives inside that frame
    if (!IS_TOP_FRAME && !found) {
      wrapperEl.classList.remove('visible');
      return;
    }

    if (!found && detectedItems.length === 0) {
      wrapperEl.classList.remove('visible');
      return;
    }

    if (found && found.kind === 'video') {
      const rect = found.el.getBoundingClientRect();
      const inView =
        rect.width >= 200 &&
        rect.height >= 120 &&
        rect.bottom > 40 &&
        rect.top < window.innerHeight - 20;
      if (inView) {
        wrapperEl.classList.add('visible');
        const right = Math.max(12, window.innerWidth - rect.right + 12);
        const top = Math.max(12, rect.top + 12);
        wrapperEl.style.top = `${top}px`;
        wrapperEl.style.right = `${right}px`;
        wrapperEl.style.bottom = 'auto';
        return;
      }
      if (!IS_TOP_FRAME) {
        wrapperEl.classList.remove('visible');
        return;
      }
    }

    wrapperEl.classList.add('visible');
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
    const thumbnailUrl = resolveBestThumbnail(el);
    sendRuntime({
      type: 'DOM_MEDIA_SIGNAL',
      kind,
      src,
      title: getBestPageTitle(),
      thumbnailUrl,
    }).then((res) => {
      if (res?.items) {
        detectedItems = res.items;
      }
      scheduleUpdate();
    });
  }

  function sendPageMetaSignal() {
    if (!IS_TOP_FRAME) return;
    const title = getBestPageTitle();
    const thumbnailUrl = extractPageMetaThumbnail();
    if (title || thumbnailUrl) {
      sendRuntime({ type: 'PAGE_META_SIGNAL', title, thumbnailUrl });
    }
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
      const stored = await ext.storage.local.get({
        floatingButtonEnabled: true,
        ignoredDomains: [],
      });
      floatingEnabled = stored.floatingButtonEnabled !== false;
      ignoredDomains = Array.isArray(stored.ignoredDomains) ? stored.ignoredDomains : [];
    } catch {
      floatingEnabled = true;
    }

    attachMediaListeners(document);
    sendPageMetaSignal();
    if (IS_TOP_FRAME) {
      const initial = await sendRuntime({ type: 'GET_TAB_MEDIA' });
      if (initial?.items) detectedItems = initial.items;
    }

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
        sendPageMetaSignal();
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
      } else if (message?.type === 'SHOW_TOAST') {
        displayToast(message.message || '', Boolean(message.isError));
      }
    });

    ext.storage.onChanged.addListener((changes, areaName) => {
      if (areaName !== 'local') return;
      if (changes.floatingButtonEnabled) {
        floatingEnabled = changes.floatingButtonEnabled.newValue !== false;
      }
      if (changes.ignoredDomains) {
        ignoredDomains = Array.isArray(changes.ignoredDomains.newValue)
          ? changes.ignoredDomains.newValue
          : [];
      }
      scheduleUpdate();
    });
  }

  init();
})();
