'use strict';

const { normalizeChannel } = require('./schedulerLogic');

const CHANNEL_ORDER = ['podcast', 'minddecoded', 'founders', 'tiktok'];

/**
 * Pick the next queued job, rotating across channels when more than one
 * channel is waiting. Within a channel the original FIFO order is preserved.
 */
function pickNextQueuedItem(queue, lastChannel) {
  const items = Array.isArray(queue) ? queue : [];
  const queued = items.filter((item) => item && item.status === 'queued');
  if (!queued.length) return null;
  if (!lastChannel) return queued[0];

  const last = normalizeChannel(lastChannel);
  const start = Math.max(0, CHANNEL_ORDER.indexOf(last));
  for (let step = 1; step <= CHANNEL_ORDER.length; step += 1) {
    const channel = CHANNEL_ORDER[(start + step) % CHANNEL_ORDER.length];
    const match = queued.find((item) => normalizeChannel(item.channel) === channel);
    if (match) return match;
  }
  return queued[0];
}

function shouldRetryQueueItem(item, code, signal, message) {
  const { isRetryableProcessFailure } = require('./processExit');
  if (!item) return false;
  if ((item.retryCount || 0) >= 1) return false;
  return isRetryableProcessFailure(code, signal, message);
}

module.exports = { pickNextQueuedItem, shouldRetryQueueItem, CHANNEL_ORDER };
