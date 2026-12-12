/**
 * Pure media classification, domain mute matching, and download interception rules.
 */

const PLATFORM_PATTERNS = [
  { name: 'YouTube Music', type: 'audio', re: /^https?:\/\/music\.youtube\.com\/(watch|playlist)/i },
  { name: 'YouTube', type: 'video', re: /^https?:\/\/(www\.|m\.)?(youtube\.com\/(watch|shorts|live|playlist)|youtu\.be\/)/i },
  { name: 'Twitch', type: 'video', re: /^https?:\/\/(www\.)?twitch\.tv\/(videos\/|[^/]+\/clip\/|[^/?#]+$)/i },
  { name: 'Vimeo', type: 'video', re: /^https?:\/\/(www\.)?vimeo\.com\/\d+/i },
  { name: 'SoundCloud', type: 'audio', re: /^https?:\/\/(www\.|m\.)?soundcloud\.com\/[^/]+\/[^/]+/i },
  { name: 'Bandcamp', type: 'audio', re: /^https?:\/\/[^.]+\.bandcamp\.com\/(track|album)\//i },
  { name: 'TikTok', type: 'video', re: /^https?:\/\/(www\.|vm\.)?tiktok\.com\/.+video/i },
  { name: 'Instagram', type: 'video', re: /^https?:\/\/(www\.)?instagram\.com\/(reel|p|tv)\//i },
  { name: 'X / Twitter', type: 'video', re: /^https?:\/\/(x\.com|twitter\.com)\/[^/]+\/status\/\d+/i },
  { name: 'Dailymotion', type: 'video', re: /^https?:\/\/(www\.)?dailymotion\.com\/video\//i },
  { name: 'Kick', type: 'video', re: /^https?:\/\/(www\.)?kick\.com\/[^/]+\/videos\//i },
];

const VIDEO_EXTS = new Set(['mp4', 'mkv', 'webm', 'mov', 'm4v', 'flv']);
const AUDIO_EXTS = new Set(['mp3', 'm4a', 'aac', 'flac', 'ogg', 'opus', 'wav']);
const STREAM_EXTS = new Set(['m3u8', 'mpd']);
const SEGMENT_EXTS = new Set(['ts', 'm4s', 'm4f', 'cmfv', 'cmfa']);
const GENERIC_MEDIA_STEMS = new Set([
  'master', 'index', 'playlist', 'manifest', 'chunklist', 'prog_index',
  'stream', 'video', 'audio', 'media', 'player', 'embed', 'playback',
  'videoplayback', 'hls', 'dash', 'live', 'feed', 'download', 'file',
  'untitled', 'source', 'main', 'watch', 'default', 'null', 'undefined',
]);
const INTERCEPT_EXTS = new Set([
  'mp4', 'mkv', 'webm', 'mov', 'm4v', 'avi',
  'mp3', 'm4a', 'aac', 'flac', 'ogg', 'opus', 'wav',
  'zip', 'rar', '7z', 'tar', 'gz', 'xz', 'iso', 'deb', 'appimage', 'exe', 'msi',
]);

const MIN_VIDEO_BYTES = 150 * 1024;
const MIN_AUDIO_BYTES = 50 * 1024;
const MIN_INTERCEPT_BYTES = 512 * 1024;

export function getHostname(url) {
  try {
    return new URL(url).hostname.toLowerCase();
  } catch {
    return '';
  }
}

export function extractYouTubeVideoId(rawUrl = '') {
  if (!rawUrl || typeof rawUrl !== 'string') return '';
  try {
    const u = new URL(rawUrl);
    const host = u.hostname.toLowerCase().replace(/^www\./, '').replace(/^m\./, '');
    if (host === 'youtu.be') {
      const seg = u.pathname.split('/').filter(Boolean)[0] || '';
      return /^[a-zA-Z0-9_-]{11}$/.test(seg) ? seg : '';
    }
    if (host === 'youtube.com' || host === 'music.youtube.com') {
      const v = u.searchParams.get('v') || '';
      if (/^[a-zA-Z0-9_-]{11}$/.test(v)) return v;
      const parts = u.pathname.split('/').filter(Boolean);
      if (parts.length >= 2 && ['shorts', 'live', 'embed'].includes(parts[0])) {
        return /^[a-zA-Z0-9_-]{11}$/.test(parts[1]) ? parts[1] : '';
      }
    }
  } catch {
    return '';
  }
  return '';
}

export function deriveThumbnailUrl(rawUrl = '') {
  const ytId = extractYouTubeVideoId(rawUrl);
  return ytId ? `https://i.ytimg.com/vi/${ytId}/hqdefault.jpg` : '';
}

export function sanitizeThumbnailUrl(rawUrl = '') {
  const text = String(rawUrl || '').trim();
  if (!text) return '';
  if (/^https?:\/\//i.test(text) && text.length <= 2048) {
    return text;
  }
  if (/^data:image\/(jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$/i.test(text) && text.length <= 49152) {
    return text;
  }
  return '';
}

export function isGenericMediaName(rawName = '') {
  const text = String(rawName || '').trim();
  if (!text) return true;
  if (/^https?:\/\//i.test(text)) return true;

  const stem = text
    .replace(/\.(m3u8|mpd|mp4|mkv|webm|mov|m4v|flv|mp3|m4a|aac|flac|ogg|opus|wav|ts|m4s)$/i, '')
    .trim()
    .toLowerCase();
  if (!stem || stem.length <= 2) return true;
  if (GENERIC_MEDIA_STEMS.has(stem)) return true;
  if (/^(chunklist|prog_index|playlist|manifest|index|master|stream|video|audio|seg|segment|chunk|part|frag|init)[_-][a-z0-9]{1,14}$/i.test(stem)) {
    return true;
  }
  if (/^\d{3,4}p?(_\d+k.*)?$/i.test(stem)) return true;
  if (/^\d+$/.test(stem) || /^[a-f0-9]{16,}$/i.test(stem)) return true;
  return false;
}

export function isDomainIgnored(hostname, ignoredDomains = []) {
  const cleanHost = (hostname || '').toLowerCase().trim();
  if (!cleanHost || !Array.isArray(ignoredDomains)) return false;
  return ignoredDomains.some((dom) => {
    const cleanDom = String(dom || '').toLowerCase().trim();
    if (!cleanDom) return false;
    return cleanHost === cleanDom || cleanHost.endsWith(`.${cleanDom}`);
  });
}

export function detectPlatform(url) {
  if (!url || typeof url !== 'string') return null;
  for (const entry of PLATFORM_PATTERNS) {
    if (entry.re.test(url)) {
      return { name: entry.name, mediaType: entry.type };
    }
  }
  return null;
}

export function getUrlExtension(url) {
  try {
    const pathname = new URL(url).pathname.toLowerCase();
    const lastSeg = pathname.split('/').pop() || '';
    const dotIdx = lastSeg.lastIndexOf('.');
    if (dotIdx <= 0) return '';
    return lastSeg.slice(dotIdx + 1);
  } catch {
    return '';
  }
}

export function extractFilename(url, contentDisposition = '', fallback = 'media') {
  if (contentDisposition) {
    const starMatch = contentDisposition.match(/filename\*\s*=\s*UTF-8''([^;\r\n]+)/i);
    if (starMatch) {
      try {
        return decodeURIComponent(starMatch[1].replace(/["']/g, '').trim());
      } catch {
        // fall through
      }
    }
    const basicMatch = contentDisposition.match(/filename\s*=\s*"?([^";\r\n]+)"?/i);
    if (basicMatch) {
      return basicMatch[1].trim();
    }
  }
  try {
    const pathname = new URL(url).pathname;
    const base = pathname.split('/').pop() || '';
    if (base && base.includes('.')) {
      return decodeURIComponent(base).slice(0, 90);
    }
  } catch {
    // ignore
  }
  return fallback;
}

export function shouldIgnoreSniffedUrl(url, tabUrl = '') {
  if (!url || typeof url !== 'string') return true;
  const lower = url.toLowerCase();
  if (!lower.startsWith('http://') && !lower.startsWith('https://')) return true;
  if (lower.startsWith('http://127.0.0.1') || lower.startsWith('http://localhost')) return true;

  if (
    lower.includes('googlevideo.com/videoplayback') ||
    lower.includes('manifest.googlevideo.com/')
  ) {
    return true;
  }
  if (tabUrl && detectPlatform(tabUrl)?.name.startsWith('YouTube') && lower.includes('youtube.com/api/')) {
    return true;
  }

  const ext = getUrlExtension(url);
  if (SEGMENT_EXTS.has(ext)) return true;

  if (!STREAM_EXTS.has(ext) && /[?&](range|bytestart|sq|seg)=/i.test(lower)) {
    return true;
  }
  return false;
}

export function classifyNetworkMedia({
  url,
  mimeType = '',
  contentLength = null,
  contentDisposition = '',
  tabUrl = '',
  tabTitle = '',
  thumbnailUrl = '',
}) {
  if (shouldIgnoreSniffedUrl(url, tabUrl)) return null;

  const mime = (mimeType || '').split(';')[0].trim().toLowerCase();
  const ext = getUrlExtension(url);
  const size = Number.isFinite(contentLength) && contentLength > 0 ? Number(contentLength) : null;

  let mediaType = null;
  let streamKind = 'direct';
  let formatLabel = ext ? ext.toUpperCase() : '';

  if (ext === 'm3u8' || mime === 'application/vnd.apple.mpegurl' || mime === 'application/x-mpegurl') {
    mediaType = 'video';
    streamKind = 'hls';
    formatLabel = 'HLS';
  } else if (ext === 'mpd' || mime === 'application/dash+xml') {
    mediaType = 'video';
    streamKind = 'dash';
    formatLabel = 'DASH';
  } else if (mime.startsWith('video/') || VIDEO_EXTS.has(ext)) {
    if (size !== null && size < MIN_VIDEO_BYTES) return null;
    mediaType = 'video';
    formatLabel = (ext || mime.split('/')[1] || 'MP4').toUpperCase();
  } else if (mime.startsWith('audio/') || AUDIO_EXTS.has(ext)) {
    if (size !== null && size < MIN_AUDIO_BYTES) return null;
    mediaType = 'audio';
    formatLabel = (ext || mime.split('/')[1] || 'AUDIO').toUpperCase();
  } else {
    return null;
  }

  const cdName = contentDisposition ? extractFilename('', contentDisposition, '') : '';
  const urlName = extractFilename(url, '', '');
  const cleanTab = (tabTitle || '').replace(/\s+/g, ' ').trim();
  const hasGoodTabTitle = Boolean(cleanTab && !isGenericMediaName(cleanTab));

  let cleanTitle = '';
  if (cdName && !isGenericMediaName(cdName)) {
    cleanTitle = cdName;
  } else if (streamKind === 'hls' || streamKind === 'dash') {
    cleanTitle = hasGoodTabTitle
      ? cleanTab
      : (!isGenericMediaName(urlName) ? urlName : (cleanTab || urlName || 'Archivo multimedia'));
  } else if (urlName && !isGenericMediaName(urlName)) {
    cleanTitle = urlName;
  } else {
    cleanTitle = hasGoodTabTitle ? cleanTab : (urlName || cleanTab || 'Archivo multimedia');
  }
  return {
    id: `${streamKind}:${url}`,
    url,
    title: cleanTitle,
    mediaType,
    streamKind,
    formatLabel,
    mimeType: mime,
    sizeBytes: size,
    referer: tabUrl || '',
    thumbnailUrl: sanitizeThumbnailUrl(thumbnailUrl) || deriveThumbnailUrl(tabUrl) || deriveThumbnailUrl(url),
    isDirectStream: true,
    detectedAt: Date.now(),
  };
}

export function shouldInterceptBrowserDownload({ url = '', filename = '', mime = '', fileSize = 0 }) {
  const lowerUrl = (url || '').toLowerCase();
  if (!lowerUrl.startsWith('http://') && !lowerUrl.startsWith('https://')) return false;
  if (lowerUrl.startsWith('http://127.0.0.1') || lowerUrl.startsWith('http://localhost')) return false;

  if (Number.isFinite(fileSize) && fileSize > 0 && fileSize < MIN_INTERCEPT_BYTES) {
    return false;
  }

  const extFromName = (filename || '').split('.').pop()?.toLowerCase() || '';
  const extFromUrl = getUrlExtension(url);
  const ext = INTERCEPT_EXTS.has(extFromName) ? extFromName : extFromUrl;
  const cleanMime = (mime || '').split(';')[0].trim().toLowerCase();

  return INTERCEPT_EXTS.has(ext) || cleanMime.startsWith('video/') || cleanMime.startsWith('audio/');
}

export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '';
  const units = ['B', 'KB', 'MB', 'GB'];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}
