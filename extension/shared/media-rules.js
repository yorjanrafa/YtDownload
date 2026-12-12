/**
 * Pure media classification and XDM-style network stream filtering rules.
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

const MIN_VIDEO_BYTES = 150 * 1024;
const MIN_AUDIO_BYTES = 50 * 1024;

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

  // Suppress raw googlevideo / DASH chunk spam when already on YouTube (handled as rich platform page)
  if (lower.includes('googlevideo.com/videoplayback')) return true;
  if (tabUrl && detectPlatform(tabUrl)?.name.startsWith('YouTube') && lower.includes('youtube.com/api/')) {
    return true;
  }

  const ext = getUrlExtension(url);
  if (SEGMENT_EXTS.has(ext)) return true;

  // Ignore small byte-range chunk fetches when not a manifest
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

  const cleanTitle = extractFilename(url, contentDisposition, tabTitle || 'Archivo multimedia');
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
    isDirectStream: true,
    detectedAt: Date.now(),
  };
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
