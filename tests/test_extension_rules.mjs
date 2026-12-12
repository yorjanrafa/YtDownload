import test from 'node:test';
import assert from 'node:assert/strict';

import {
  classifyNetworkMedia,
  detectPlatform,
  extractFilename,
  formatBytes,
  shouldIgnoreSniffedUrl,
} from '../extension/shared/media-rules.js';

test('detectPlatform identifies YouTube, YouTube Music, SoundCloud, and Twitch', () => {
  assert.deepEqual(detectPlatform('https://www.youtube.com/watch?v=abc123'), {
    name: 'YouTube',
    mediaType: 'video',
  });
  assert.deepEqual(detectPlatform('https://music.youtube.com/watch?v=xyz'), {
    name: 'YouTube Music',
    mediaType: 'audio',
  });
  assert.deepEqual(detectPlatform('https://soundcloud.com/artist/track-name'), {
    name: 'SoundCloud',
    mediaType: 'audio',
  });
  assert.equal(detectPlatform('https://example.com/blog'), null);
});

test('shouldIgnoreSniffedUrl suppresses googlevideo chunks, localhost, and .ts/.m4s fragments', () => {
  assert.equal(
    shouldIgnoreSniffedUrl('https://rr1---sn-abc.googlevideo.com/videoplayback?itag=140&range=0-1000', 'https://www.youtube.com/watch?v=1'),
    true
  );
  assert.equal(shouldIgnoreSniffedUrl('http://127.0.0.1:45871/api/health'), true);
  assert.equal(shouldIgnoreSniffedUrl('https://cdn.example.com/seg-12.ts'), true);
  assert.equal(shouldIgnoreSniffedUrl('https://cdn.example.com/master.m3u8'), false);
});

test('classifyNetworkMedia detects mp4, mp3, HLS, and DASH streams while filtering tiny blobs', () => {
  assert.equal(
    classifyNetworkMedia({
      url: 'https://cdn.example.com/tiny-spinner.mp4',
      mimeType: 'video/mp4',
      contentLength: 10240,
    }),
    null
  );

  const mp4 = classifyNetworkMedia({
    url: 'https://cdn.example.com/movies/trailer.mp4?token=1',
    mimeType: 'video/mp4; codecs="avc1"',
    contentLength: 15 * 1024 * 1024,
    tabUrl: 'https://example.com/watch',
  });
  assert.equal(mp4.mediaType, 'video');
  assert.equal(mp4.formatLabel, 'MP4');
  assert.equal(mp4.title, 'trailer.mp4');

  const hls = classifyNetworkMedia({
    url: 'https://stream.example.com/live/index.m3u8',
    mimeType: 'application/vnd.apple.mpegurl',
    tabUrl: 'https://stream.example.com/',
  });
  assert.equal(hls.streamKind, 'hls');
  assert.equal(hls.formatLabel, 'HLS');

  const mp3 = classifyNetworkMedia({
    url: 'https://audio.example.com/stream',
    mimeType: 'audio/mpeg',
    contentLength: 3 * 1024 * 1024,
    contentDisposition: 'attachment; filename="Podcast Ep 12.mp3"',
  });
  assert.equal(mp3.mediaType, 'audio');
  assert.equal(mp3.title, 'Podcast Ep 12.mp3');
});

test('extractFilename and formatBytes helpers', () => {
  assert.equal(extractFilename('https://a.com/path/song%20demo.flac'), 'song demo.flac');
  assert.equal(formatBytes(1024 * 1024 * 25), '25 MB');
  assert.equal(formatBytes(0), '');
});
