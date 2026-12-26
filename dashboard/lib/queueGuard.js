'use strict';

function extractVideoId(url) {
  try {
    const u = new URL(url);
    const host = u.hostname.replace(/^www\./, '');
    if (host === 'youtu.be') return u.pathname.slice(1).split('?')[0] || null;
    if (host === 'youtube.com' || host === 'm.youtube.com') {
      if (u.pathname.startsWith('/shorts/')) return u.pathname.slice(8).split('/')[0] || null;
      if (u.pathname.startsWith('/live/')) return u.pathname.slice(6).split('/')[0] || null;
      return u.searchParams.get('v') || null;
    }
  } catch {
    /* ignore malformed URLs */
  }
  return null;
}

const ACTIVE_QUEUE_STATUSES = new Set([
  'queued',
  'downloading',
  'transcribing',
  'generating_clips',
  'scheduled',
  'done',
]);

function findDuplicateQueueItem(queue, url) {
  const items = Array.isArray(queue?.queue) ? queue.queue : [];
  const videoId = extractVideoId(url);
  const trimmed = String(url || '').trim();
  return items.find((item) => {
    if (!ACTIVE_QUEUE_STATUSES.has(item.status)) return false;
    if (item.url && item.url.trim() === trimmed) return true;
    if (videoId && extractVideoId(item.url) === videoId) return true;
    return false;
  }) || null;
}

module.exports = { extractVideoId, findDuplicateQueueItem, ACTIVE_QUEUE_STATUSES };
