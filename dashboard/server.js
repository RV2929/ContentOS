const express = require('express');
const fs = require('fs');
const path = require('path');
const { exec, spawn } = require('child_process');
const { promisify } = require('util');
const execAsync = promisify(exec);
const { google } = require('googleapis');
const { loadJSON, saveJSON } = require('./lib/jsonStore');
const { extractVideoId, findDuplicateQueueItem } = require('./lib/queueGuard');
const { formatProcessExit } = require('./lib/processExit');
const { pickNextQueuedItem, shouldRetryQueueItem } = require('./lib/queuePick');
const { hasGitMetadata } = require('./lib/gitSync');
const {
  CONTENTOS_DIR,
  dataDir,
  clipsBaseDir,
  downloadsDir,
  pythonBin,
  publicBaseUrl,
} = require('./lib/paths');
const {
  normalizeChannel,
  isTiktokChannel,
  resolveAccountIdForChannel,
  classifyUploadError,
  recoverStuckSchedule,
  applyTransientRetry,
  shouldDeleteClip,
  instagramReady,
  CHANNEL_CLIP_FOLDERS,
  DEFAULT_YOUTUBE_ACCOUNTS,
  LEGACY_FALLBACK_ACCOUNT_ID,
  dailyInstagramCap,
} = require('./lib/schedulerLogic');
const {
  UPLOAD_STATE_FILENAME,
  emptyUploadState,
  loadUploadState,
  extractUploadErrorDetails,
  classifyYoutubeUploadError,
  applyErrorDetails,
  pauseProjectForQuota,
  pauseChannelForLimit,
  noteChannelSuccess,
  noteProjectAttempt,
  projectIsPaused,
  channelIsPaused,
  pickNextYoutubeUpload,
  migrateUploadSchedule,
  healthYoutubePayload,
  successfulUploadsInWindow,
} = require('./lib/youtubeUploadPolicy');
const {
  diskUsage,
  shouldPauseForStorage,
  isNoSpaceError,
  isStoragePauseError,
  healthDiskPayload,
} = require('./lib/diskGuard');
const {
  sweepDownloads,
  sweepStaleJsonTemps,
} = require('./lib/mediaCleanup');
const {
  tiktokChannelEnabled,
  tiktokPublishEnabled,
  canPublishTiktokNow,
  canStartTiktokWork,
  MAX_FINISHED_CLIPS,
} = require('./lib/tiktokLogic');
const { clipBlockedForMetadataReview } = require('./lib/metadataGuard');
const { followLineFor, instagramFollowLineFor, stripFollowLines } = require('./lib/channelBranding');
const { clipBlockedForTopicFit, decideTopicFit, healthTopicFitPayload } = require('./lib/topicFit');

function loadDotEnv() {
  const envPath = path.join(CONTENTOS_DIR, '.env');
  if (!fs.existsSync(envPath)) return;
  for (const line of fs.readFileSync(envPath, 'utf8').split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#') || !trimmed.includes('=')) continue;
    const idx = trimmed.indexOf('=');
    const key = trimmed.slice(0, idx).trim();
    const value = trimmed.slice(idx + 1).trim().replace(/^['"]|['"]$/g, '');
    if (key && process.env[key] == null) process.env[key] = value;
  }
}
loadDotEnv();

const app = express();
app.use(express.json());
const PORT = process.env.PORT || 3000;
// PUBLIC_URL / VIDEO_BASE_URL is the permanent HTTPS origin (Railway domain).
// Falls back to localhost for local-only use.
const PUBLIC_URL = publicBaseUrl(PORT);
// Clips are split by channel: clips/podcast/, clips/minddecoded/, clips/founders/.
// Legacy clips/football/ and clips/streamers/ folders are still scanned.
const CLIPS_BASE_DIR = clipsBaseDir();
const DATA_DIR = dataDir();
function clipsDirFor(channel) {
  return path.join(CLIPS_BASE_DIR, normalizeChannel(channel));
}

// Resolve a clip filename to its on-disk path. Prefers the channel tagged in
// schedule.json/state.json (fast path — one stat), but falls back to checking
// both channel subfolders and the legacy flat clips/ dir so a missing/stale
// channel tag, or a file that hasn't been migrated yet, can never turn into a
// false 404.
function resolveClipPath(filename) {
  filename = path.basename(filename); // prevent path traversal via ../
  const sched = loadSchedule()[filename];
  const state = loadJSON(STATE_FILE, {})[filename];
  const taggedChannel = sched?.channel || state?.channel;
  if (taggedChannel) {
    const preferred = path.join(clipsDirFor(taggedChannel), filename);
    if (fs.existsSync(preferred)) return preferred;
  }
  for (const dir of [...CHANNEL_CLIP_FOLDERS.map(folder => path.join(CLIPS_BASE_DIR, folder)), CLIPS_BASE_DIR]) {
    const p = path.join(dir, filename);
    if (fs.existsSync(p)) return p;
  }
  return path.join(clipsDirFor(taggedChannel || 'podcast'), filename);
}

// Scans clips/podcast/, clips/minddecoded/, clips/founders/, the legacy
// football/streamers folders, and (for safety) the legacy flat clips/ dir.
// Returns Map<filename, { channel, dir }> — folder location is
// authoritative for channel when known, since schedule.json may not have an
// entry yet (freshly clipped) or ever (manually-uploaded clips).
function listAllClipFiles() {
  const found = new Map();
  for (const folder of CHANNEL_CLIP_FOLDERS) {
    const dir = path.join(CLIPS_BASE_DIR, folder);
    const channel = normalizeChannel(folder);
    let files = [];
    try { files = fs.readdirSync(dir).filter(f => /\.(mp4|mov|webm|avi)$/i.test(f)); } catch (_) { /* not created yet */ }
    for (const f of files) {
      if (!found.has(f)) found.set(f, { channel, dir });
    }
  }
  let legacy = [];
  try { legacy = fs.readdirSync(CLIPS_BASE_DIR).filter(f => /\.(mp4|mov|webm|avi)$/i.test(f)); } catch (_) { /* clips dir may not exist yet */ }
  for (const f of legacy) {
    if (!found.has(f)) found.set(f, { channel: null, dir: CLIPS_BASE_DIR });
  }
  return found;
}

const STATE_FILE = path.join(DATA_DIR, 'state.json');
const CONFIG_FILE = path.join(DATA_DIR, 'config.json');
const CREDENTIALS_FILE = path.join(DATA_DIR, 'yt-credentials.json');
const LEGACY_TOKENS_FILE = path.join(DATA_DIR, 'yt-tokens.json');
// Each connected YouTube channel gets its own token file so multiple accounts
// can be authorized and used simultaneously.
function tokensFileFor(accountId) {
  return path.join(DATA_DIR, `yt-tokens-${accountId}.json`);
}
const SCHEDULE_FILE  = path.join(DATA_DIR, 'schedule.json');
const QUEUE_FILE     = path.join(DATA_DIR, 'queue.json');
const QUEUE_DATA_FILE = path.join(__dirname, 'public', 'queue-data.json');
const RUN_SH             = path.join(CONTENTOS_DIR, 'run.sh');
const VENV_PYTHON        = pythonBin();
const INSTAGRAM_POSTER   = path.join(CONTENTOS_DIR, 'instagram_poster.py');
const TIKTOK_PIPELINE    = path.join(CONTENTOS_DIR, 'tiktok_speed.py');
const ZERNIO_POSTER      = path.join(CONTENTOS_DIR, 'zernio_poster.py');
const METADATA_REVIEW    = path.join(CONTENTOS_DIR, 'review_pending_metadata.py');
const TIKTOK_STATE_FILE  = path.join(DATA_DIR, 'tiktok-state.json');
const PERFORMANCE_COLLECTOR   = path.join(CONTENTOS_DIR, 'collect_performance.py');
const PERFORMANCE_STATE_FILE  = path.join(DATA_DIR, 'performance-state.json');
const ALERTS_LOG_FILE         = path.join(DATA_DIR, 'alerts.log');
const CONNECTION_STATE_FILE   = path.join(DATA_DIR, 'connection-check-state.json');
const PIPELINE_ERROR_STATE_FILE = path.join(DATA_DIR, 'pipeline-error-check-state.json');
const DOWNLOADS_DIR             = downloadsDir();
const CLEANUP_HOLD_MS           = Number(process.env.CLEANUP_HOLD_MS || 0);
const DELETE_CLIPS_AFTER_UPLOAD = !['0', 'false', 'no'].includes(String(process.env.DELETE_CLIPS_AFTER_UPLOAD || '1').toLowerCase());
const PERFORMANCE_LOG_FILE    = path.join(DATA_DIR, 'performance.log');
const PERFORMANCE_JSONL_FILE  = path.join(DATA_DIR, 'performance.jsonl');
const pausedAccounts = new Set();
let diskCleanupRunning = false;
const YOUTUBE_UPLOAD_STATE_FILE = path.join(DATA_DIR, UPLOAD_STATE_FILENAME);
let youtubeUploadState = emptyUploadState();
let youtubeUploadInFlight = null;
let schedulerTickRunning = false;

// youtube (full scope) is required for both videos.insert and videos.update (cross-linking)
const SCOPES = [
  'https://www.googleapis.com/auth/youtube',
];

const DEFAULT_CONFIG = {
  accounts: [
    ...DEFAULT_YOUTUBE_ACCOUNTS,
    { id: 'ig-1', platform: 'instagram', name: 'Main Instagram' }
  ]
};

// Channel → YouTube account mapping lives in lib/schedulerLogic.js.

// In-memory upload jobs: jobId → { status, percent, filename, videoId?, error? }
const uploadJobs = new Map();

// Filenames the scheduler is currently uploading (prevents double-firing)
const schedulingInProgress = new Set();
// Upload start times — used to detect stuck entries (> 30 min)
const schedulingStartedAt = new Map();
// Filenames currently being sent to Instagram
const bufferInProgress = new Set();

// ── GitHub sync ───────────────────────────────────────────────────────────────
// Writes clips-data.json and pushes to GitHub so Vercel reads fresh data
// without needing a tunnel. Debounced so rapid back-to-back changes only
// trigger one push.

const CLIPS_DATA_FILE = path.join(__dirname, 'public', 'clips-data.json');
let _syncTimer = null;

function scheduleSyncToGitHub(reason) {
  if (['0', 'false', 'no'].includes(String(process.env.SYNC_TO_GITHUB || '1').toLowerCase())) return;
  if (_syncTimer) clearTimeout(_syncTimer);
  _syncTimer = setTimeout(() => {
    _syncTimer = null;
    syncToGitHub(reason).catch(err => console.error('[sync]', err.message));
  }, 3000);
}

async function syncToGitHub(label) {
  try {
    const clipFiles = listAllClipFiles();
    const files = Array.from(clipFiles.keys()).sort();

    const state    = loadJSON(STATE_FILE, {});
    const schedule = loadSchedule();

    const clips = files.map(filename => {
      const stem = filename.replace(/\.[^.]+$/, '');
      const s    = state[filename]    || {};
      const sch  = schedule[filename] || {};
      const pending = sch.status === 'pending' || sch.status === 'uploading';
      const thumbFile = path.join(THUMBNAILS_DIR, `${stem}.jpg`);
      return {
        filename,
        status:        s.status    || 'ready',
        youtubeId:     s.youtubeId || '',
        scheduledAt:   pending ? sch.scheduledAt : null,
        scheduleStatus: sch.status || null,
        title:         sch.title   || '',
        channel:       normalizeChannel(clipFiles.get(filename)?.channel || sch.channel || s.channel || 'podcast'),
        thumbnailPath: fs.existsSync(thumbFile) ? `/thumbnails/${stem}.jpg` : null,
      };
    });

    saveJSON(CLIPS_DATA_FILE, { lastUpdated: new Date().toISOString(), clips });

    // Railway copies the app into /app without .git. Skip quietly instead of
    // logging "fatal: not a git repository" on every dashboard sync.
    if (!hasGitMetadata(__dirname) && !hasGitMetadata(CONTENTOS_DIR)) return;

    await execAsync('git add public/clips-data.json public/thumbnails/ public/queue-data.json', { cwd: __dirname });
    try {
      await execAsync(`git commit -m "sync: ${label}"`, { cwd: __dirname });
      await execAsync('git push', { cwd: __dirname });
      console.log(`[sync] Pushed to GitHub — ${clips.length} clip(s)`);
    } catch (e) {
      const out = (e.stderr || '') + (e.stdout || '');
      if (!out.includes('nothing to commit') && !out.includes('up to date')) {
        console.error('[sync] git error:', out.trim());
      }
    }
  } catch (err) {
    console.error('[sync] failed:', err.message);
  }
}
// ── URL Queue ─────────────────────────────────────────────────────────────────

const memoryStore = { queue: null, schedule: null };
let pausedForStorage = false;
let pauseReason = null;
let storageRetryTimer = null;

function persistOrRemember(kind, file, data) {
  memoryStore[kind] = data;
  try {
    saveJSON(file, data);
    memoryStore[kind] = null;
    return true;
  } catch (err) {
    if (!isNoSpaceError(err)) throw err;
    pausedForStorage = true;
    pauseReason = 'low disk space';
    console.error(`[disk] Could not persist ${path.basename(file)}: ${err.message}`);
    return false;
  }
}

function flushMemoryStore() {
  if (memoryStore.queue) persistOrRemember('queue', QUEUE_FILE, memoryStore.queue);
  if (memoryStore.schedule) persistOrRemember('schedule', SCHEDULE_FILE, memoryStore.schedule);
}

function loadQueue() {
  if (memoryStore.queue) return memoryStore.queue;
  return loadJSON(QUEUE_FILE, { queue: [] });
}
function saveQueue(q) { persistOrRemember('queue', QUEUE_FILE, q); }

function updateQueueItem(id, updates) {
  const q = loadQueue();
  const item = q.queue.find(i => i.id === id);
  if (item) Object.assign(item, updates);
  saveQueue(q);
}

function writeQueueData() {
  const q = loadQueue();
  saveJSON(QUEUE_DATA_FILE, q);
}

// GET /api/queue — full queue state
app.get('/api/queue', (req, res) => res.json(loadQueue()));

app.get('/api/health', (req, res) => {
  const usage = diskUsage(DATA_DIR);
  refreshStoragePause(usage);
  let youtube = null;
  try {
    youtube = healthYoutubePayload(youtubeUploadState, loadSchedule(), new Date());
  } catch (err) {
    youtube = { error: err.message };
  }
  res.json({
    ok: true,
    service: 'ContentOS',
    publicUrl: PUBLIC_URL,
    youtube,
    ...healthDiskPayload(usage, { pausedForStorage, pauseReason }),
    ...healthTopicFitPayload(loadSchedule()),
  });
});

async function fetchYoutubeOembed(url) {
  const endpoint = `https://www.youtube.com/oembed?url=${encodeURIComponent(url)}&format=json`;
  const response = await fetch(endpoint, { signal: AbortSignal.timeout(4000) });
  if (!response.ok) return null;
  return response.json();
}

// POST /api/queue — add a URL
app.post('/api/queue', async (req, res) => {
  const { url, channel, skipCaptions } = req.body || {};
  if (!url || !/^https?:\/\//i.test(url.trim())) {
    return res.status(400).json({ error: 'Valid YouTube URL required' });
  }

  const trimmed = url.trim();
  const q       = loadQueue();
  const duplicate = findDuplicateQueueItem(q, trimmed);
  if (duplicate) {
    return res.status(409).json({
      error: 'URL already queued or processed',
      id: duplicate.id,
      status: duplicate.status,
    });
  }

  let requestedChannel = normalizeChannel(channel);
  let sourceTitle = '';
  let topicFit = null;
  if (!isTiktokChannel(requestedChannel)) {
    try {
      const oembed = await fetchYoutubeOembed(trimmed);
      sourceTitle = (oembed && oembed.title) || '';
      const author = (oembed && oembed.author_name) || '';
      if (sourceTitle || author) {
        topicFit = decideTopicFit(`${sourceTitle} ${author}`, requestedChannel);
        if (topicFit.action === 'reassign') {
          console.log(`[queue] Reassigning ${trimmed} from ${requestedChannel} to ${topicFit.channel} (${topicFit.reason})`);
          requestedChannel = topicFit.channel;
        }
      }
    } catch (err) {
      console.warn(`[queue] Could not score source fit for ${trimmed}: ${err.message}`);
    }
  }

  const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  q.queue.push({
    id, url: trimmed, title: sourceTitle, status: 'queued',
    channel: requestedChannel,
    skipCaptions: !!skipCaptions,
    addedAt: new Date().toISOString(), startedAt: null,
    completedAt: null, clipsCount: 0, batchId: null, error: null,
    topicFitAction: topicFit ? topicFit.action : null,
    topicFitReason: topicFit ? topicFit.reason : null,
  });
  saveQueue(q);
  writeQueueData();
  scheduleSyncToGitHub('queue: added URL');
  processQueue();
  res.json({ ok: true, id, channel: requestedChannel, title: sourceTitle });
});

// DELETE /api/queue/:id — remove an item (not while processing)
app.delete('/api/queue/:id', (req, res) => {
  const q = loadQueue();
  const item = q.queue.find(i => i.id === req.params.id);
  if (!item) return res.status(404).json({ error: 'Not found' });
  if (['downloading', 'transcribing', 'generating_clips'].includes(item.status)) {
    return res.status(409).json({ error: 'Cannot remove — item is currently processing' });
  }
  q.queue = q.queue.filter(i => i.id !== req.params.id);
  saveQueue(q);
  writeQueueData();
  scheduleSyncToGitHub('queue: removed item');
  res.json({ ok: true });
});

// ── Queue processor ───────────────────────────────────────────────────────────

let queueBusy = false;
let lastQueueChannel = null;
let tiktokBusy = false;
let lastTiktokDiscoveryAt = 0;

function dirBytes(dir) {
  let total = 0;
  let entries = [];
  try { entries = fs.readdirSync(dir); } catch (_) { return 0; }
  for (const name of entries) {
    const filePath = path.join(dir, name);
    try {
      const stat = fs.statSync(filePath);
      if (stat.isFile()) total += stat.size;
      else if (stat.isDirectory()) total += dirBytes(filePath);
    } catch (_) { /* ignore races */ }
  }
  return total;
}

function tiktokDiskSnapshot() {
  const clipsDir = path.join(CLIPS_BASE_DIR, 'tiktok');
  const dlDir = path.join(DOWNLOADS_DIR, 'tiktok');
  const schedule = loadSchedule();
  let finishedUnposted = 0;
  try {
    for (const name of fs.readdirSync(clipsDir)) {
      if (!/\.mp4$/i.test(name)) continue;
      const entry = schedule[name] || {};
      if (entry.status === 'done' && entry.fileDeleted) continue;
      if (entry.status !== 'done') finishedUnposted += 1;
    }
  } catch (_) { /* folder may not exist yet */ }
  return {
    tiktokBytes: dirBytes(clipsDir) + dirBytes(dlDir),
    finishedUnposted,
    freeBytes: currentDiskUsage().freeBytes,
  };
}

function tiktokWorkAllowed() {
  const snap = tiktokDiskSnapshot();
  return canStartTiktokWork(snap);
}

function pickTiktokQueuedItem(queue) {
  return (queue || []).find((item) => item && item.status === 'queued' && isTiktokChannel(item.channel)) || null;
}

async function processQueue() {
  if (queueBusy) return;
  flushMemoryStore();
  try { maybeRunDiskCleanup(); } catch (err) {
    console.error(`[disk] Pre-queue cleanup failed: ${err.message}`);
  }
  if (!queueBusy) {
    try {
      const deleted = sweepDownloads(DOWNLOADS_DIR);
      if (deleted.length) console.log(`[disk] Removed ${deleted.length} leftover download file(s)`);
    } catch (err) {
      console.error(`[disk] Download sweep failed: ${err.message}`);
    }
  }
  const storagePaused = refreshStoragePause();
  const q = loadQueue();
  let next = null;
  if (storagePaused) {
    // YouTube jobs wait for the 1.5 GiB floor. TikTok section downloads are
    // small enough to keep going as long as the 230 MB / 256 MB floors hold.
    const tiktokNext = pickTiktokQueuedItem(q.queue);
    if (tiktokNext && tiktokWorkAllowed().ok) next = tiktokNext;
    else {
      scheduleStorageRetry();
      return;
    }
  } else {
    next = pickNextQueuedItem(q.queue, lastQueueChannel);
    if (next && isTiktokChannel(next.channel) && !tiktokWorkAllowed().ok) {
      const youtubeNext = (q.queue || []).find((item) => item && item.status === 'queued' && !isTiktokChannel(item.channel));
      next = youtubeNext || null;
      if (!next) return;
    }
  }
  if (!next) return;

  queueBusy = true;
  const { id, url } = next;
  const channel = normalizeChannel(next.channel);
  const skipCaptions = !!next.skipCaptions;
  lastQueueChannel = channel;
  console.log(`[queue] Starting: ${url} (channel: ${channel})`);

  try {
    updateQueueItem(id, { status: 'downloading', startedAt: new Date().toISOString() });
    writeQueueData();
    scheduleSyncToGitHub(`queue: downloading`);

    // Snapshot schedule keys so we can detect newly added batch after run
    const schedBefore = new Set(Object.keys(loadSchedule()));

    await new Promise((resolve, reject) => {
      const isTiktok = isTiktokChannel(channel);
      const proc = isTiktok
        ? spawn(VENV_PYTHON, [TIKTOK_PIPELINE, '--url', url, '--channel', 'tiktok'], {
            cwd: CONTENTOS_DIR,
            env: { ...process.env, TIKTOK_ALLOW_MANUAL: '1' },
          })
        : spawn('bash', skipCaptions ? [RUN_SH, url, '--channel', channel, '--skip-captions'] : [RUN_SH, url, '--channel', channel], { cwd: CONTENTOS_DIR });
      let stderr = '';

      proc.stdout.on('data', chunk => {
        const text = chunk.toString();
        process.stdout.write(text);

        // Detect pipeline step from _header() output and update status
        if      (text.includes('Step 2:')) { updateQueueItem(id, { status: 'transcribing' });    writeQueueData(); scheduleSyncToGitHub('queue: transcribing'); }
        else if (text.includes('Step 3:') ||
                 text.includes('Step 4:')) { updateQueueItem(id, { status: 'generating_clips' }); writeQueueData(); scheduleSyncToGitHub('queue: generating clips'); }
      });

      proc.stderr.on('data', chunk => { stderr += chunk.toString(); process.stderr.write(chunk); });
      proc.on('close', (code, signal) => {
        if (code === 0) resolve();
        else {
          const err = new Error(formatProcessExit(code, signal, stderr));
          err.exitCode = code;
          err.exitSignal = signal || null;
          reject(err);
        }
      });
    });

    // Detect new schedule entries to get batchId and clip count
    const schedAfter = loadSchedule();
    const newFiles   = Object.keys(schedAfter).filter(f => !schedBefore.has(f));
    const batchId    = newFiles.length ? schedAfter[newFiles[0]].batchId || null : null;

    updateQueueItem(id, { status: 'scheduled', completedAt: new Date().toISOString(), clipsCount: newFiles.length, batchId });
    writeQueueData();
    scheduleSyncToGitHub(`queue: scheduled ${newFiles.length} clip(s)`);
    console.log(`[queue] Done: ${url} → ${newFiles.length} clip(s) scheduled`);

  } catch (err) {
    const current = loadQueue().queue.find(i => i.id === id) || next;
    if (isStoragePauseError(err)) {
      console.warn(`[queue] Pausing after storage pressure: ${err.message}`);
      updateQueueItem(id, {
        status: 'queued',
        startedAt: null,
        completedAt: null,
        error: null,
      });
      writeQueueData();
      pausedForStorage = true;
      pauseReason = 'low disk space';
      try { sweepDownloads(DOWNLOADS_DIR); } catch (_) { /* best effort */ }
      scheduleStorageRetry();
    } else if (shouldRetryQueueItem(current, err.exitCode, err.exitSignal, err.message)) {
      console.warn(`[queue] Retrying once after: ${err.message}`);
      updateQueueItem(id, {
        status: 'queued',
        retryCount: (current.retryCount || 0) + 1,
        startedAt: null,
        completedAt: null,
        error: err.message.slice(0, 300),
      });
      writeQueueData();
      scheduleSyncToGitHub('queue: retrying after process kill');
    } else {
      console.error('[queue] Failed:', err.message);
      updateQueueItem(id, { status: 'failed', completedAt: new Date().toISOString(), error: err.message.slice(0, 300) });
      writeQueueData();
      scheduleSyncToGitHub('queue: failed');
    }
  } finally {
    queueBusy = false;
    if (pausedForStorage) scheduleStorageRetry();
    else setTimeout(processQueue, 2000); // pick up next item if any
  }
}

// Called after cross-linking completes to mark queue item 'done'
function markQueueBatchDone(batchId) {
  if (!batchId) return;
  const q = loadQueue();
  const item = q.queue.find(i => i.batchId === batchId && i.status === 'scheduled');
  if (!item) return;
  item.status = 'done';
  item.completedAt = new Date().toISOString();
  saveQueue(q);
  writeQueueData();
  scheduleSyncToGitHub(`queue: done batch ${batchId}`);
}

function currentDiskUsage() {
  return diskUsage(DATA_DIR);
}

function refreshStoragePause(usage = currentDiskUsage()) {
  const nextPaused = shouldPauseForStorage(usage, { paused: pausedForStorage });
  if (nextPaused && !pausedForStorage) {
    pauseReason = `only ${usage.freeBytes} bytes free`;
    console.warn(`[disk] Pausing downloads/rendering — ${pauseReason}`);
  } else if (!nextPaused && pausedForStorage) {
    console.log(`[disk] Resuming queue processing — ${usage.freeBytes} bytes free`);
    pauseReason = null;
  }
  pausedForStorage = nextPaused;
  return pausedForStorage;
}

function recoverStorageFailures() {
  const q = loadQueue();
  let changed = false;
  for (const item of q.queue || []) {
    if (item.status === 'failed' && isStoragePauseError({ message: item.error || '' })) {
      item.status = 'queued';
      item.startedAt = null;
      item.completedAt = null;
      item.error = null;
      changed = true;
    }
  }
  if (changed) {
    saveQueue(q);
    console.log('[queue] Re-queued items that failed because the disk was full');
  }
}

function runStartupDiskRecovery() {
  try { sweepStaleJsonTemps(DATA_DIR); } catch (err) {
    console.error(`[disk] Temp JSON sweep failed: ${err.message}`);
  }
  try {
    const deleted = sweepDownloads(DOWNLOADS_DIR);
    if (deleted.length) console.log(`[disk] Removed ${deleted.length} leftover download file(s) at startup`);
  } catch (err) {
    console.error(`[disk] Download sweep failed: ${err.message}`);
  }
  try { maybeRunDiskCleanup(); } catch (err) {
    console.error(`[disk] Posted-clip cleanup failed: ${err.message}`);
  }
  refreshStoragePause();
}

function scheduleStorageRetry() {
  if (storageRetryTimer) return;
  storageRetryTimer = setTimeout(() => {
    storageRetryTimer = null;
    flushMemoryStore();
    try { maybeRunDiskCleanup(); } catch (err) {
      console.error(`[disk] Cleanup during pause failed: ${err.message}`);
    }
    refreshStoragePause();
    processQueue();
  }, 30000);
}

// Recover leftover downloads and posted clips before any JSON write so a full
// disk can still boot far enough to listen and resume posting.
runStartupDiskRecovery();

// Reset any items stuck mid-processing (e.g. after server restart)
(function recoverStuckItems() {
  try {
    const q = loadQueue();
    const stuck = ['downloading', 'transcribing', 'generating_clips'];
    let changed = false;
    for (const item of q.queue) {
      if (stuck.includes(item.status)) { item.status = 'queued'; item.startedAt = null; changed = true; }
    }
    if (changed) { saveQueue(q); console.log('[queue] Reset stuck items to queued'); }
    recoverStorageFailures();
  } catch (err) {
    console.error(`[queue] Startup recovery skipped: ${err.message}`);
  }
})();

function saveYoutubeUploadState() {
  try {
    saveJSON(YOUTUBE_UPLOAD_STATE_FILE, youtubeUploadState);
  } catch (err) {
    if (!isNoSpaceError(err)) throw err;
    pausedForStorage = true;
    pauseReason = 'low disk space';
    console.error(`[disk] Could not persist ${UPLOAD_STATE_FILENAME}: ${err.message}`);
  }
}

function loadYoutubeUploadState() {
  youtubeUploadState = loadUploadState(loadJSON(YOUTUBE_UPLOAD_STATE_FILE, null));
  youtubeUploadState.inFlight = null;
}

(function recoverStuckScheduleEntries() {
  try {
    loadYoutubeUploadState();
    const sched = loadSchedule();
    const { changed } = recoverStuckSchedule(sched);
    const migrated = migrateUploadSchedule(sched, youtubeUploadState, new Date());
    if (changed || migrated.revived || migrated.moved) {
      saveSchedule(sched);
      saveYoutubeUploadState();
      if (changed) console.log('[scheduler] Reset stuck uploading entries to pending');
      if (migrated.revived) {
        console.log(`[scheduler] Restored ${migrated.revived} clip(s) that failed only because of YouTube quota or upload limits`);
      }
      if (migrated.moved) {
        console.log(`[scheduler] Rescheduled ${migrated.moved} pending clip(s) across the day`);
      }
    } else {
      saveYoutubeUploadState();
    }
  } catch (err) {
    console.error(`[scheduler] Startup recovery skipped: ${err.message}`);
  }
})();

// ── Batch IDs currently being cross-linked (prevents duplicate runs) ──────────
const crossLinkInProgress = new Set();

// ── Helpers ──────────────────────────────────────────────────────────────────

function saveSchedule(data) {
  if (Array.isArray(data) || typeof data !== 'object' || data === null) {
    const msg = `saveSchedule REFUSED: attempted to write a ${Array.isArray(data) ? 'array' : typeof data} to schedule.json — caller stack:\n${new Error().stack}`;
    console.error(msg);
    appendAlert('CRITICAL: saveSchedule refused a non-dictionary write to schedule.json. Check server logs immediately.');
    throw new Error(msg);
  }
  persistOrRemember('schedule', SCHEDULE_FILE, data);
}

function connectedYoutubeAccountIds() {
  const ids = new Set();
  for (const account of getYoutubeAccounts()) {
    if (fs.existsSync(tokensFileFor(account.id))) ids.add(account.id);
  }
  if (fs.existsSync(tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID))) {
    ids.add(LEGACY_FALLBACK_ACCOUNT_ID);
  }
  return ids;
}

function ensureConfig() {
  if (!fs.existsSync(CONFIG_FILE)) {
    saveJSON(CONFIG_FILE, DEFAULT_CONFIG);
  } else {
    const config = loadJSON(CONFIG_FILE, DEFAULT_CONFIG);
    const accounts = Array.isArray(config.accounts) ? config.accounts : [];
    let changed = false;

    // Drop the unused legacy default so Accounts lists the 3 rebranded channels.
    const legacyDefault = accounts.find(a => a.id === LEGACY_FALLBACK_ACCOUNT_ID && a.platform === 'youtube');
    if (legacyDefault && (!legacyDefault.name || legacyDefault.name === 'Main YouTube')) {
      config.accounts = accounts.filter(a => a.id !== LEGACY_FALLBACK_ACCOUNT_ID);
      changed = true;
    }

    const nextAccounts = Array.isArray(config.accounts) ? config.accounts : [];
    for (const def of DEFAULT_YOUTUBE_ACCOUNTS) {
      const existing = nextAccounts.find(a => a.id === def.id);
      if (!existing) {
        nextAccounts.push({ ...def });
        changed = true;
      } else if (existing.name !== def.name || existing.platform !== 'youtube') {
        existing.name = def.name;
        existing.platform = 'youtube';
        changed = true;
      }
    }
    if (!nextAccounts.some(a => a.platform === 'instagram')) {
      nextAccounts.push({ id: 'ig-1', platform: 'instagram', name: 'Main Instagram' });
      changed = true;
    }
    config.accounts = nextAccounts;
    if (changed) saveJSON(CONFIG_FILE, config);
  }

  // If someone already connected the old yt-1 account, reuse those tokens for Clipperz29.
  const clipperzId = DEFAULT_YOUTUBE_ACCOUNTS[0].id;
  const legacyTokens = tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID);
  const clipperzTokens = tokensFileFor(clipperzId);
  if (fs.existsSync(legacyTokens) && !fs.existsSync(clipperzTokens)) {
    fs.copyFileSync(legacyTokens, clipperzTokens);
    console.log(`[migrate] yt-tokens-${LEGACY_FALLBACK_ACCOUNT_ID}.json → yt-tokens-${clipperzId}.json (Clipperz29)`);
  }
}

function getYoutubeAccounts() {
  ensureConfig();
  return (loadJSON(CONFIG_FILE, DEFAULT_CONFIG).accounts || []).filter(a => a.platform === 'youtube');
}

// One-time migration: the old single-account setup stored tokens at
// yt-tokens.json. Move it onto the first configured YouTube account so
// existing connections keep working after upgrading to multi-account support.
function migrateLegacyTokens() {
  if (!fs.existsSync(LEGACY_TOKENS_FILE)) return;
  const firstYt = getYoutubeAccounts()[0];
  if (!firstYt) return; // no account to migrate into yet — leave legacy file alone
  const dest = tokensFileFor(firstYt.id);
  if (!fs.existsSync(dest)) {
    fs.copyFileSync(LEGACY_TOKENS_FILE, dest);
    console.log(`[migrate] yt-tokens.json → yt-tokens-${firstYt.id}.json (${firstYt.name})`);
  }
  fs.unlinkSync(LEGACY_TOKENS_FILE);
}
try { migrateLegacyTokens(); } catch (err) {
  console.error(`[migrate] Legacy token migration skipped: ${err.message}`);
}

// One-time migration: tag any pre-existing queue/schedule entries created
// before multi-channel support with the "podcast" channel so they keep
// routing to the original Clipperz29 account.
function migrateChannelTags() {
  const q = loadJSON(QUEUE_FILE, { queue: [] });
  let queueChanged = false;
  for (const item of q.queue) {
    if (!item.channel) { item.channel = 'podcast'; queueChanged = true; }
  }
  if (queueChanged) saveJSON(QUEUE_FILE, q);

  const sched = loadJSON(SCHEDULE_FILE, {});
  let schedChanged = false;
  for (const entry of Object.values(sched)) {
    if (!entry.channel) { entry.channel = 'podcast'; schedChanged = true; }
  }
  if (schedChanged) saveSchedule(sched);
}
try { migrateChannelTags(); } catch (err) {
  console.error(`[migrate] Channel tag migration skipped: ${err.message}`);
}

function loadSchedule() {
  if (memoryStore.schedule) return memoryStore.schedule;
  return loadJSON(SCHEDULE_FILE, {});
}

function materializeCredentialsFromEnv() {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  const credsJson = (process.env.YT_CREDENTIALS_JSON || '').trim();
  if (credsJson && !fs.existsSync(CREDENTIALS_FILE)) {
    try { saveJSON(CREDENTIALS_FILE, JSON.parse(credsJson)); }
    catch (err) { console.error('[auth] YT_CREDENTIALS_JSON is not valid JSON:', err.message); }
  }
  const tokensJson = (process.env.YT_TOKENS_JSON || '').trim();
  if (tokensJson) {
    try {
      const parsed = JSON.parse(tokensJson);
      for (const [accountId, tokens] of Object.entries(parsed)) {
        const dest = tokensFileFor(accountId);
        if (!fs.existsSync(dest)) saveJSON(dest, tokens);
      }
    } catch (err) {
      console.error('[auth] YT_TOKENS_JSON is not valid JSON:', err.message);
    }
  }
}
try { materializeCredentialsFromEnv(); } catch (err) {
  console.error(`[auth] Credential materialize skipped: ${err.message}`);
}

function loadCredentials() {
  const envId = (process.env.YT_CLIENT_ID || '').trim();
  const envSecret = (process.env.YT_CLIENT_SECRET || '').trim();
  if (envId && envSecret) return { client_id: envId, client_secret: envSecret };
  const raw = loadJSON(CREDENTIALS_FILE, null);
  if (!raw) return null;
  // Support { installed: {...} }, { web: {...} }, or flat { client_id, client_secret }
  const c = raw.installed || raw.web || raw;
  return (c.client_id && c.client_secret) ? c : null;
}

function getOAuthClient() {
  const creds = loadCredentials();
  if (!creds) throw new Error('No YouTube credentials configured');
  return new google.auth.OAuth2(
    creds.client_id,
    creds.client_secret,
    `${PUBLIC_URL}/auth/youtube/callback`
  );
}

function tokensForAccount(accountId) {
  const direct = loadJSON(tokensFileFor(accountId), null);
  if (direct) return { tokens: direct, tokensFile: tokensFileFor(accountId) };
  if (accountId === DEFAULT_YOUTUBE_ACCOUNTS[0].id) {
    const legacyFile = tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID);
    const legacy = loadJSON(legacyFile, null);
    if (legacy) return { tokens: legacy, tokensFile: legacyFile };
  }
  return { tokens: null, tokensFile: tokensFileFor(accountId) };
}

function getAuthedClient(accountId) {
  if (!accountId) throw new Error('accountId required');
  const client = getOAuthClient();
  const { tokens, tokensFile } = tokensForAccount(accountId);
  if (!tokens) throw new Error('That YouTube account is not connected — please authorize it first');
  client.setCredentials(tokens);
  // Persist refreshed tokens automatically
  client.on('tokens', (fresh) => {
    const current = loadJSON(tokensFile, {});
    saveJSON(tokensFile, { ...current, ...fresh });
  });
  return client;
}

// ── Express setup ─────────────────────────────────────────────────────────────

app.use(express.static(path.join(__dirname, 'public')));

// ── Video streaming (range request support for seeking) ───────────────────────

app.all('/clips/:filename', (req, res) => {
  const filename = decodeURIComponent(req.params.filename);
  const filePath = resolveClipPath(filename);
  if (!filePath.startsWith(CLIPS_BASE_DIR + path.sep))
    return res.status(403).send('Forbidden');
  if (!fs.existsSync(filePath)) return res.status(404).send('Not found');

  const { size } = fs.statSync(filePath);
  const isHead = req.method === 'HEAD';
  const range = req.headers.range;
  if (range) {
    const [s, e] = range.replace(/bytes=/, '').split('-');
    const start = parseInt(s, 10);
    const end = e ? parseInt(e, 10) : size - 1;
    res.writeHead(206, {
      'Content-Range': `bytes ${start}-${end}/${size}`,
      'Accept-Ranges': 'bytes',
      'Content-Length': end - start + 1,
      'Content-Type': 'video/mp4',
    });
    if (isHead) return res.end();
    fs.createReadStream(filePath, { start, end }).pipe(res);
  } else {
    res.writeHead(200, { 'Content-Length': size, 'Content-Type': 'video/mp4', 'Accept-Ranges': 'bytes' });
    if (isHead) return res.end();
    fs.createReadStream(filePath).pipe(res);
  }
});

// ── Clips ─────────────────────────────────────────────────────────────────────

const THUMBNAILS_DIR = path.join(__dirname, 'public', 'thumbnails');

app.get('/api/clips', (req, res) => {
  const clipFiles = listAllClipFiles();
  const files = Array.from(clipFiles.keys()).sort();

  const state = loadJSON(STATE_FILE, {});
  const schedule = loadSchedule();
  res.json(files.map(filename => {
    const sched = schedule[filename];
    const schedPending = sched?.status === 'pending' || sched?.status === 'uploading';
    const stem = filename.replace(/\.[^.]+$/, '');
    const thumbFile = path.join(THUMBNAILS_DIR, `${stem}.jpg`);
    const thumbnailUrl = fs.existsSync(thumbFile)
      ? `${PUBLIC_URL}/thumbnails/${stem}.jpg`
      : null;
    return {
      filename,
      status: state[filename]?.status || 'ready',
      platform: state[filename]?.platform || '',
      account: state[filename]?.account || '',
      youtubeId: state[filename]?.youtubeId || '',
      scheduledAt: schedPending ? sched.scheduledAt : null,
      scheduleStatus: sched?.status || null,
      bufferStatus: sched?.bufferStatus || null,
      channel: normalizeChannel(clipFiles.get(filename)?.channel || sched?.channel || state[filename]?.channel || 'podcast'),
      thumbnailUrl,
    };
  }));
});

app.put('/api/clips/:filename', (req, res) => {
  const filename = decodeURIComponent(req.params.filename);
  const state = loadJSON(STATE_FILE, {});
  state[filename] = { ...(state[filename] || {}), ...req.body };
  saveJSON(STATE_FILE, state);
  res.json({ ok: true });
});

// ── Performance ───────────────────────────────────────────────────────────────
// performance.jsonl has one row per clip per day it was collected (collect_performance.py
// appends daily). Keep only the most recent row per (filename, platform) so the
// dashboard shows current stats, not history.

function loadLatestPerformance() {
  let raw;
  try { raw = fs.readFileSync(PERFORMANCE_JSONL_FILE, 'utf8'); } catch { return []; }

  const latest = new Map(); // `${filename}::${platform}` → row
  for (const line of raw.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    let row;
    try { row = JSON.parse(trimmed); } catch { continue; }
    if (!row.filename || !row.platform) continue;
    const key = `${row.filename}::${row.platform}`;
    const existing = latest.get(key);
    if (!existing || new Date(row.collectedAt || row.date) > new Date(existing.collectedAt || existing.date)) {
      latest.set(key, row);
    }
  }
  return Array.from(latest.values());
}

app.get('/api/performance', (req, res) => res.json(loadLatestPerformance()));

// ── Accounts ──────────────────────────────────────────────────────────────────

app.get('/api/accounts', (req, res) => {
  ensureConfig();
  res.json(loadJSON(CONFIG_FILE, DEFAULT_CONFIG).accounts || []);
});

app.post('/api/accounts', (req, res) => {
  const { platform, name } = req.body;
  if (!platform || !name?.trim()) return res.status(400).json({ error: 'platform and name required' });
  ensureConfig();
  const config = loadJSON(CONFIG_FILE, DEFAULT_CONFIG);
  const id = `${platform.slice(0, 2)}-${Date.now()}`;
  const account = { id, platform: platform.toLowerCase(), name: name.trim() };
  config.accounts.push(account);
  saveJSON(CONFIG_FILE, config);
  res.json({ ok: true, account });
});

app.delete('/api/accounts/:id', (req, res) => {
  ensureConfig();
  const config = loadJSON(CONFIG_FILE, DEFAULT_CONFIG);
  config.accounts = (config.accounts || []).filter(a => a.id !== req.params.id);
  saveJSON(CONFIG_FILE, config);
  res.json({ ok: true });
});

// ── YouTube OAuth ──────────────────────────────────────────────────────────────

app.get('/auth/youtube', (req, res) => {
  const { accountId } = req.query;
  if (!accountId) return res.redirect('/?yt_error=' + encodeURIComponent('No account selected to connect'));
  try {
    const url = getOAuthClient().generateAuthUrl({
      access_type: 'offline',
      scope: SCOPES,
      prompt: 'consent', // always get refresh_token
      state: accountId, // carried through the redirect so the callback knows which account this is
    });
    res.redirect(url);
  } catch (e) {
    res.redirect('/?yt_error=' + encodeURIComponent(e.message));
  }
});

app.get('/auth/youtube/callback', async (req, res) => {
  const { code, error, state } = req.query;
  if (error) return res.redirect('/?yt_error=' + encodeURIComponent(error));
  if (!code) return res.redirect('/?yt_error=no_code');
  if (!state) return res.redirect('/?yt_error=' + encodeURIComponent('Missing account reference'));
  try {
    const { tokens } = await getOAuthClient().getToken(code);
    saveJSON(tokensFileFor(state), tokens);
    pausedAccounts.delete(state);
    res.redirect('/?yt_connected=' + encodeURIComponent(state));
  } catch (e) {
    res.redirect('/?yt_error=' + encodeURIComponent(e.message));
  }
});

// ── YouTube API endpoints ──────────────────────────────────────────────────────

// Returns connection status for every configured YouTube account. Shared by
// the route below and the daily connection-health check so both use exactly
// the same logic instead of duplicating the OAuth/API-call flow.
async function getYoutubeStatuses() {
  const hasCreds = !!loadCredentials();
  const ytAccounts = getYoutubeAccounts();

  if (!hasCreds) {
    return {
      hasCredentials: false,
      accounts: ytAccounts.map(a => ({ id: a.id, name: a.name, connected: false })),
    };
  }

  const accounts = await Promise.all(ytAccounts.map(async (a) => {
    const tokens = loadJSON(tokensFileFor(a.id), null)
      || (a.id === DEFAULT_YOUTUBE_ACCOUNTS[0].id ? loadJSON(tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID), null) : null);
    if (!tokens) return { id: a.id, name: a.name, connected: false };
    try {
      const client = getOAuthClient();
      client.setCredentials(tokens);
      const yt = google.youtube({ version: 'v3', auth: client });
      const { data } = await yt.channels.list({ part: ['snippet'], mine: true });
      const channelName = data.items?.[0]?.snippet?.title || 'Your Channel';
      return { id: a.id, name: a.name, connected: true, channelName };
    } catch (e) {
      return { id: a.id, name: a.name, connected: false, error: e.message };
    }
  }));

  return { hasCredentials: true, accounts };
}

app.get('/api/youtube/status', async (req, res) => {
  res.json(await getYoutubeStatuses());
});

app.post('/api/youtube/credentials', (req, res) => {
  const { client_id, client_secret } = req.body;
  if (!client_id?.trim() || !client_secret?.trim())
    return res.status(400).json({ error: 'client_id and client_secret are required' });
  saveJSON(CREDENTIALS_FILE, { web: { client_id: client_id.trim(), client_secret: client_secret.trim() } });
  // Clear stale tokens for every account — refresh tokens are tied to the OAuth client
  for (const a of getYoutubeAccounts()) {
    const f = tokensFileFor(a.id);
    if (fs.existsSync(f)) fs.unlinkSync(f);
  }
  const legacyOnSave = tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID);
  if (fs.existsSync(legacyOnSave)) fs.unlinkSync(legacyOnSave);
  res.json({ ok: true });
});

// Reset credentials entirely (removes the OAuth app + every account's tokens)
app.delete('/api/youtube/credentials', (req, res) => {
  if (fs.existsSync(CREDENTIALS_FILE)) fs.unlinkSync(CREDENTIALS_FILE);
  for (const a of getYoutubeAccounts()) {
    const f = tokensFileFor(a.id);
    if (fs.existsSync(f)) fs.unlinkSync(f);
  }
  const legacyOnReset = tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID);
  if (fs.existsSync(legacyOnReset)) fs.unlinkSync(legacyOnReset);
  res.json({ ok: true });
});

// Disconnect a single YouTube account without touching the others
app.delete('/api/youtube/disconnect/:accountId', (req, res) => {
  const f = tokensFileFor(req.params.accountId);
  if (fs.existsSync(f)) fs.unlinkSync(f);
  if (req.params.accountId === DEFAULT_YOUTUBE_ACCOUNTS[0].id) {
    const legacy = tokensFileFor(LEGACY_FALLBACK_ACCOUNT_ID);
    if (fs.existsSync(legacy)) fs.unlinkSync(legacy);
  }
  res.json({ ok: true });
});

// ── Upload ────────────────────────────────────────────────────────────────────

function handleInstagramUpload(req, res) {
  const { filename } = req.body;
  if (!filename) return res.status(400).json({ error: 'filename required' });

  const filePath = resolveClipPath(filename);
  if (!fs.existsSync(filePath)) return res.status(404).json({ error: 'Clip not found' });

  if (!instagramConfigured()) {
    return res.status(400).json({ error: 'IG_USER_ID and IG_ACCESS_TOKEN must be set' });
  }

  if (bufferInProgress.has(filename)) return res.status(409).json({ error: 'Already posting to Instagram' });

  const existingEntry = loadSchedule()[filename];
  if (!existingEntry || !existingEntry.title || !existingEntry.channel) {
    return res.status(400).json({
      error: `No scheduled entry with metadata found for "${filename}" in schedule.json. ` +
             `Run the pipeline to generate metadata before retrying.`,
    });
  }
  if (isTiktokChannel(existingEntry.channel)) {
    return res.status(400).json({ error: 'TikTok Speed clips cannot be posted to Instagram' });
  }

  const title  = existingEntry.title;
  const caption = buildInstagramCaption(title, existingEntry);

  const s = loadSchedule();
  s[filename].bufferStatus = 'uploading';
  saveSchedule(s);

  bufferInProgress.add(filename);
  res.json({ ok: true });

  doInstagramPost(filePath, filename, caption)
    .then((result) => {
      const s2 = loadSchedule();
      if (s2[filename]) {
        s2[filename].bufferStatus = 'done';
        s2[filename].bufferDoneAt = new Date().toISOString();
        if (result?.updateId) s2[filename].bufferPostId = result.updateId;
        delete s2[filename].bufferError;
        saveSchedule(s2);
      }
      console.log(`[instagram] Manual post done: ${filename}`);
      scheduleSyncToGitHub(`instagram done ${filename}`);
    })
    .catch(err => {
      console.error(`[instagram] Manual post failed ${filename}: ${err.message}`);
      const s2 = loadSchedule();
      if (s2[filename]) {
        s2[filename].bufferStatus = 'failed';
        s2[filename].bufferError  = err.message.slice(0, 200);
        saveSchedule(s2);
      }
      scheduleSyncToGitHub(`instagram failed ${filename}`);
    })
    .finally(() => bufferInProgress.delete(filename));
}

app.post('/api/upload/instagram', handleInstagramUpload);
app.post('/api/upload/buffer', handleInstagramUpload);

app.post('/api/upload/youtube', (req, res) => {
  const { filename, title, description, visibility, accountId } = req.body;
  if (!filename) return res.status(400).json({ error: 'filename required' });
  if (!accountId) return res.status(400).json({ error: 'Choose which YouTube account to upload to' });

  const scheduled = loadSchedule()[filename];
  if (scheduled && isTiktokChannel(scheduled.channel)) {
    return res.status(400).json({ error: 'TikTok Speed clips cannot be uploaded to YouTube' });
  }

  const filePath = resolveClipPath(filename);
  if (!fs.existsSync(filePath)) return res.status(404).json({ error: 'Clip not found' });
  if (!tokensForAccount(accountId).tokens) return res.status(401).json({ error: 'That YouTube account is not connected' });
  if (youtubeUploadInFlight) {
    return res.status(409).json({ error: 'Another YouTube upload is already in progress', inFlight: youtubeUploadInFlight });
  }
  const schedule = loadSchedule();
  const channel = normalizeChannel((schedule[filename] && schedule[filename].channel) || 'podcast');
  if (projectIsPaused(youtubeUploadState, new Date())) {
    return res.status(429).json({
      error: 'YouTube project upload quota is paused until the next Pacific reset',
      pauseUntil: youtubeUploadState.project.pauseUntil,
    });
  }
  if (channelIsPaused(youtubeUploadState, channel, new Date())) {
    return res.status(429).json({
      error: `YouTube channel ${channel} is paused after uploadLimitExceeded`,
      nextProbeAt: youtubeUploadState.channels[channel] && youtubeUploadState.channels[channel].nextProbeAt,
    });
  }

  const jobId = `yt-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
  uploadJobs.set(jobId, { status: 'starting', percent: 0, filename });

  res.json({ jobId });

  doUpload(jobId, filePath, filename, {
    title, description, visibility, accountId,
    channel: scheduled?.channel || 'podcast',
  }).catch(console.error);
});

async function doUpload(jobId, filePath, filename, meta) {
  const set = (update) => uploadJobs.set(jobId, { ...uploadJobs.get(jobId), ...update });
  try {
    set({ status: 'uploading', percent: 0 });

    const client = getAuthedClient(meta.accountId);
    const youtube = google.youtube({ version: 'v3', auth: client });
    const fileSize = fs.statSync(filePath).size;

    const FOLLOW_LINE = followLineFor(meta.channel || 'podcast') || 'Follow @Clipperz29 for daily clips';
    const rawDesc = stripFollowLines(meta.description?.trim() || '');
    const descWithFollow = rawDesc ? rawDesc + '\n\n' + FOLLOW_LINE : FOLLOW_LINE;
    const desc = descWithFollow.toLowerCase().includes('#shorts')
      ? descWithFollow
      : descWithFollow + '\n\n#Shorts';

    const { data } = await youtube.videos.insert(
      {
        part: ['snippet', 'status'],
        requestBody: {
          snippet: {
            title: meta.title || path.basename(filePath, path.extname(filePath)).replace(/_/g, ' '),
            description: desc,
            categoryId: '22', // People & Blogs
          },
          status: {
            privacyStatus: meta.visibility || 'private',
            selfDeclaredMadeForKids: false,
          },
        },
        media: { mimeType: 'video/mp4', body: fs.createReadStream(filePath) },
      },
      {
        onUploadProgress: (evt) => {
          if (fileSize > 0 && evt.bytesUploaded) {
            set({ percent: Math.min(99, Math.round(evt.bytesUploaded / fileSize * 100)) });
          }
        },
      }
    );

    // Persist to state
    const state = loadJSON(STATE_FILE, {});
    state[filename] = { ...(state[filename] || {}), status: 'posted', youtubeId: data.id, ytAccountId: meta.accountId };
    saveJSON(STATE_FILE, state);

    set({ status: 'complete', percent: 100, videoId: data.id, errorKind: null });
  } catch (err) {
    const details = extractUploadErrorDetails(err);
    const msg = details.message || err?.errors?.[0]?.message || err.message || 'Upload failed';
    const errorKind = classifyYoutubeUploadError(err);
    set({
      status: 'error',
      error: msg,
      errorKind,
      errorReason: details.reason,
      errorCode: details.code,
    });

    if (errorKind === 'fatal') {
      const state = loadJSON(STATE_FILE, {});
      if (state[filename]) { state[filename].status = 'failed'; saveJSON(STATE_FILE, state); }
    }
  }

  // Keep job result in memory for 10 min so SSE clients can retrieve it
  setTimeout(() => uploadJobs.delete(jobId), 10 * 60 * 1000);
}

// ── Upload progress (Server-Sent Events) ──────────────────────────────────────

app.get('/api/upload-progress/:jobId', (req, res) => {
  res.writeHead(200, {
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache',
    'Connection': 'keep-alive',
  });

  const { jobId } = req.params;
  let closed = false;

  const send = (data) => { if (!closed) res.write(`data: ${JSON.stringify(data)}\n\n`); };

  let timer;
  const tick = () => {
    const job = uploadJobs.get(jobId);
    if (!job) { send({ status: 'not_found' }); clearInterval(timer); res.end(); return; }
    send(job);
    if (job.status === 'complete' || job.status === 'error') { clearInterval(timer); res.end(); }
  };

  tick();
  timer = setInterval(tick, 600);
  req.on('close', () => { closed = true; clearInterval(timer); });
});

// ── Schedule ──────────────────────────────────────────────────────────────────

app.get('/api/schedule', (req, res) => res.json(loadSchedule()));

app.delete('/api/schedule/:filename', (req, res) => {
  const filename = decodeURIComponent(req.params.filename);
  if (schedulingInProgress.has(filename))
    return res.status(409).json({ error: 'Upload already in progress' });
  const schedule = loadSchedule();
  delete schedule[filename];
  saveSchedule(schedule);
  res.json({ ok: true });
});

// ── Cross-linking ─────────────────────────────────────────────────────────────

async function checkAndCrossLink(batchId) {
  if (crossLinkInProgress.has(batchId)) return;

  const schedule = loadSchedule();
  const batch = Object.entries(schedule).filter(([, e]) => e.batchId === batchId);
  if (!batch.length) return;

  // Already done or not all clips finished yet
  if (batch.some(([, e]) => e.crossLinked)) return;
  if (!batch.every(([, e]) => e.status === 'done' && e.videoId)) return;

  crossLinkInProgress.add(batchId);
  console.log(`[cross-link] All clips done for batch "${batchId}" — updating descriptions`);
  try {
    await crossLinkBatch(batchId, batch);
    markQueueBatchDone(batchId);
    scheduleSyncToGitHub(`cross-linked ${batchId}`);
  } finally {
    crossLinkInProgress.delete(batchId);
  }
}

async function crossLinkBatch(batchId, batch) {
  const accountId = batch.find(([, e]) => e.accountId)?.[1]?.accountId
    || resolveAccountIdForChannel(normalizeChannel(batch[0]?.[1]?.channel), connectedYoutubeAccountIds());
  let client;
  try { client = getAuthedClient(accountId); } catch (e) {
    console.error(`[cross-link] Cannot get auth client: ${e.message}`);
    return;
  }
  const youtube = google.youtube({ version: 'v3', auth: client });

  // Sort by clipIndex so the list reads Clip 1, 2, 3…
  const sorted = [...batch].sort((a, b) => (a[1].clipIndex || 0) - (b[1].clipIndex || 0));

  const seriesLines = sorted
    .map(([, e]) => `Clip ${e.clipIndex}: https://www.youtube.com/shorts/${e.videoId}`)
    .join('\n');
  const seriesFooter = `\n\n--- Watch the full series ---\n${seriesLines}`;

  for (const [filename, entry] of sorted) {
    try {
      const { data } = await youtube.videos.list({ part: ['snippet'], id: [entry.videoId] });
      const video = data.items?.[0];
      if (!video) { console.log(`[cross-link] Not found on YouTube: ${entry.videoId}`); continue; }

      const snippet = video.snippet;
      // Guard against running twice if the footer is already there
      if ((snippet.description || '').includes('--- Watch the full series ---')) {
        const s = loadSchedule();
        if (s[filename]) { s[filename].crossLinked = true; saveSchedule(s); }
        continue;
      }

      await youtube.videos.update({
        part: ['snippet'],
        requestBody: {
          id: entry.videoId,
          snippet: {
            title: snippet.title,
            description: (snippet.description || '') + seriesFooter,
            categoryId: snippet.categoryId || '22',
            ...(snippet.tags      && { tags: snippet.tags }),
            ...(snippet.defaultLanguage && { defaultLanguage: snippet.defaultLanguage }),
          },
        },
      });

      const s = loadSchedule();
      if (s[filename]) { s[filename].crossLinked = true; saveSchedule(s); }
      console.log(`[cross-link] Updated clip ${entry.clipIndex}: ${entry.videoId}`);
    } catch (err) {
      if (err.code === 403 || err.message?.includes('insufficientPermissions')) {
        console.error('[cross-link] Insufficient scope — disconnect and reconnect YouTube to grant update permission');
        break;
      }
      console.error(`[cross-link] Failed for ${filename}: ${err.message}`);
    }
  }
}

// ── Instagram helpers ─────────────────────────────────────────────────────────

function readEnvVar(key) {
  if (process.env[key]) return process.env[key];
  try {
    const envPath = path.join(CONTENTOS_DIR, '.env');
    if (!fs.existsSync(envPath)) return '';
    const re = new RegExp(`^${key}=(.+)$`);
    for (const line of fs.readFileSync(envPath, 'utf8').split('\n')) {
      const m = line.trim().match(re);
      if (m) return m[1].trim().replace(/^['"]|['"]$/g, '');
    }
  } catch (_) { }
  return '';
}

function instagramConfigured() {
  return !!(readEnvVar('IG_USER_ID') && readEnvVar('IG_ACCESS_TOKEN'));
}

async function getInstagramStatuses() {
  if (!instagramConfigured()) return [];
  return new Promise((resolve) => {
    const proc = spawn(VENV_PYTHON, [INSTAGRAM_POSTER, '--status']);
    let out = '';
    proc.stdout.on('data', d => { out += d.toString(); });
    proc.on('close', () => {
      try {
        const parsed = JSON.parse(out.trim().split('\n').pop());
        resolve([parsed]);
      } catch {
        resolve([{ platform: 'instagram', name: 'Instagram', connected: false, error: 'status check failed' }]);
      }
    });
    proc.on('error', () => resolve([{ platform: 'instagram', name: 'Instagram', connected: false }]));
  });
}

// Combined live status for the dashboard's connection-health banner. Kept
// separate from the daily alerts.log check below so polling this endpoint
// (every 60s while the dashboard is open) never spams the log — only the
// once-a-day background check writes to alerts.log.
app.get('/api/connections/status', async (req, res) => {
  const [yt, instagram] = await Promise.all([
    getYoutubeStatuses(),
    getInstagramStatuses().catch(e => {
      console.error('[connections] Instagram status check failed:', e.message);
      return [];
    }),
  ]);
  res.json({ youtube: yt.accounts, instagram, buffer: instagram });
});

// Live pipeline-error status for the dashboard's processing-error banner. Kept
// separate from the daily alerts.log check below — this just reads the queue
// already on disk, so polling it every 60s while the dashboard is open is free.
app.get('/api/pipeline/errors', (req, res) => {
  res.json({ errors: getRecentPipelineErrors() });
});

// Pulls the speaker hashtag + a few topical hashtags (contentos.py's
// generate_titles() stores these on the schedule.json entry) so Reels/TikTok
// captions carry the same identity/topic tags as the YouTube description,
// without dragging along all 6-10 of them (YouTube descriptions have more
// room than Reels/TikTok captions).
function pickHashtags(entry, maxTopical = 3) {
  const topical = Array.isArray(entry.topicalHashtags) ? entry.topicalHashtags : [];
  const tags = entry.speakerHashtag ? [entry.speakerHashtag, ...topical] : [...topical];
  return tags.slice(0, (entry.speakerHashtag ? 1 : 0) + maxTopical);
}

function dedupeTags(tags) {
  const seen = new Set();
  return tags.filter(t => {
    const key = t.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function buildInstagramCaption(title, entry = {}) {
  const clean = title.split(' ').filter(w => !w.startsWith('#')).join(' ');
  const tags = dedupeTags([...pickHashtags(entry), '#Reels', '#Instagram', '#FYP', '#Viral']);
  const follow = instagramFollowLineFor(entry.channel || 'podcast') || 'Follow @clipperz29_ for daily clips';
  return `${clean}\n\n${follow}\n\n${tags.join(' ')}`;
}

function doInstagramPost(filePath, filename, caption) {
  return new Promise((resolve, reject) => {
    const proc = spawn(VENV_PYTHON, [INSTAGRAM_POSTER, filePath, caption]);
    let out = '', err = '';
    proc.stdout.on('data', d => { const t = d.toString(); out += t; process.stdout.write(t); });
    proc.stderr.on('data', d => { err += d.toString(); process.stderr.write(d); });
    proc.on('close', code => {
      const lines = out.trim().split('\n').reverse();
      const jsonLine = lines.find(l => l.trim().startsWith('{'));
      try {
        const result = jsonLine ? JSON.parse(jsonLine) : null;
        if (result?.ok) resolve(result);
        else reject(new Error(result?.error || err.trim() || `exit ${code}`));
      } catch (_) {
        reject(new Error(err.trim() || out.trim() || `exit ${code}`));
      }
    });
  });
}

// ── Daily performance collector ────────────────────────────────────────────
// Runs collect_performance.py at most once per calendar day (gated via
// performance-state.json so a restart mid-day can't re-trigger it), piped
// into performance.log so failures/skips are visible without digging
// through the dashboard's own stdout.

function todayLocalDateString() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function runPerformanceCollector() {
  return new Promise((resolve, reject) => {
    const logStream = fs.createWriteStream(PERFORMANCE_LOG_FILE, { flags: 'a' });
    const proc = spawn(VENV_PYTHON, [PERFORMANCE_COLLECTOR]);
    proc.stdout.pipe(logStream, { end: false });
    proc.stderr.pipe(logStream, { end: false });
    proc.stdout.on('data', d => process.stdout.write(d));
    proc.stderr.on('data', d => process.stderr.write(d));
    proc.on('close', code => {
      logStream.end();
      if (code === 0) resolve();
      else reject(new Error(`collect_performance.py exited with code ${code}`));
    });
    proc.on('error', err => { logStream.end(); reject(err); });
  });
}

let performanceCollectorRunning = false;

function maybeRunPerformanceCollector() {
  if (performanceCollectorRunning) return;
  const today = todayLocalDateString();
  const state = loadJSON(PERFORMANCE_STATE_FILE, {});
  if (state.lastCollectedDate === today) return;

  performanceCollectorRunning = true;
  saveJSON(PERFORMANCE_STATE_FILE, { ...state, lastCollectedDate: today });
  console.log(`[performance] Running daily collector for ${today}…`);

  runPerformanceCollector()
    .then(() => console.log(`[performance] Collector finished for ${today}`))
    .catch(err => console.error(`[performance] Collector failed: ${err.message}`))
    .finally(() => { performanceCollectorRunning = false; });
}

// ── Daily connection-health check ───────────────────────────────────────────
// Checks YouTube + Instagram connection status once per calendar day and logs
// any disconnected account to alerts.log — so an expired OAuth token
// (invalid_grant) shows up on disk within a day instead of only being
// discovered when a scheduled clip gets stuck failing.

function appendAlert(message) {
  fs.appendFileSync(ALERTS_LOG_FILE, `${new Date().toISOString()} [ALERT] ${message}\n`);
  console.warn(`[connections] ${message}`);
}

async function runConnectionCheck() {
  const yt = await getYoutubeStatuses();
  for (const a of yt.accounts) {
    if (!a.connected) {
      appendAlert(`YouTube account "${a.name}" is disconnected${a.error ? ` (${a.error})` : ''}`);
    }
  }

  try {
    const instagram = await getInstagramStatuses();
    for (const c of instagram) {
      if (!c.connected) {
        appendAlert(`Instagram account "${c.name}" is disconnected${c.error ? ` (${c.error})` : ''}`);
      }
    }
  } catch (e) {
    appendAlert(`Instagram connection check failed: ${e.message}`);
  }
}

let connectionCheckRunning = false;

function maybeRunConnectionCheck() {
  if (connectionCheckRunning) return;
  const today = todayLocalDateString();
  const state = loadJSON(CONNECTION_STATE_FILE, {});
  if (state.lastCheckedDate === today) return;

  connectionCheckRunning = true;
  saveJSON(CONNECTION_STATE_FILE, { ...state, lastCheckedDate: today });
  console.log(`[connections] Running daily connection check for ${today}…`);

  runConnectionCheck()
    .then(() => console.log(`[connections] Check finished for ${today}`))
    .catch(err => console.error(`[connections] Check failed: ${err.message}`))
    .finally(() => { connectionCheckRunning = false; });
}

// ── Daily pipeline-error check ──────────────────────────────────────────────
// Scans the queue for videos whose processing failed (contentos.py raised
// during the pipeline, caught by the spawn handler that sets status:'failed'
// + error) in the last 24h — so a failure surfaces in alerts.log and on the
// dashboard banner within a day instead of sitting silently in the queue
// until someone happens to check it manually. Gated via
// pipeline-error-check-state.json the same way maybeRunConnectionCheck gates
// on connection-check-state.json.

function getRecentPipelineErrors() {
  const cutoff = Date.now() - 24 * 60 * 60 * 1000;
  return loadQueue().queue.filter(item => {
    if (!item.error) return false;
    const at = item.completedAt ? Date.parse(item.completedAt) : NaN;
    return !Number.isNaN(at) && at >= cutoff;
  });
}

async function runPipelineErrorCheck() {
  // Guard: schedule.json must be a plain object (dict keyed by filename).
  // If it is an array the scheduler treats numeric indices as filenames and
  // marks every pending clip failed with "File not found".
  const schedRaw = loadSchedule();
  if (Array.isArray(schedRaw)) {
    appendAlert('CRITICAL: schedule.json is an array, not a dictionary — scheduler is broken. Restore from a .bak backup immediately.');
  }

  for (const item of getRecentPipelineErrors()) {
    appendAlert(`Video processing failed for "${item.url}" (queue id ${item.id}): ${item.error}`);
  }
}

let pipelineErrorCheckRunning = false;

function maybeRunPipelineErrorCheck() {
  if (pipelineErrorCheckRunning) return;
  const today = todayLocalDateString();
  const state = loadJSON(PIPELINE_ERROR_STATE_FILE, {});
  if (state.lastCheckedDate === today) return;

  pipelineErrorCheckRunning = true;
  saveJSON(PIPELINE_ERROR_STATE_FILE, { ...state, lastCheckedDate: today });
  console.log(`[pipeline] Running daily processing-error check for ${today}…`);

  runPipelineErrorCheck()
    .then(() => console.log(`[pipeline] Check finished for ${today}`))
    .catch(err => console.error(`[pipeline] Check failed: ${err.message}`))
    .finally(() => { pipelineErrorCheckRunning = false; });
}

// ── Disk cleanup ─────────────────────────────────────────────────────────────
// Once a clip is fully posted to all enabled platforms, delete the clip file
// from disk (metadata in schedule.json is preserved). Podcast clips require
// both YouTube (status==='done') and Instagram (bufferStatus==='done') when
// Instagram is configured. MindDecoded29 and Founders29x clips only require YouTube.
// Source downloads are deleted by the pipeline immediately after clipping.
//
// Completion timestamps (ytDoneAt / bufferDoneAt) are written by the scheduler
// at the moment each platform marks done. Older entries that predate these
// fields fall back to scheduledAt + 24 h as a conservative proxy.

function safeNameSlug(text, maxLen = 40) {
  const keep = [];
  for (const ch of text) {
    if (/[a-zA-Z0-9 \-_]/.test(ch)) keep.push(ch);
  }
  return keep.join('').trim().replace(/ /g, '_').slice(0, maxLen);
}

function isClipFullyPosted(entry) {
  if (entry.status !== 'done') return false;
  const channel = normalizeChannel(entry.channel);
  if (channel === 'tiktok') return true;
  if (channel === 'podcast' && instagramConfigured()) {
    return entry.bufferStatus === 'done';
  }
  // minddecoded / founders, or Instagram not configured: YouTube only
  return true;
}

function cleanupReadyAt(entry) {
  // Returns the Date after which the clip file may be deleted (latest platform
  // done time + 24 h). Falls back to scheduledAt when timestamps are absent.
  const ytTime    = entry.ytDoneAt    ? Date.parse(entry.ytDoneAt)    : NaN;
  const bufTime   = entry.bufferDoneAt ? Date.parse(entry.bufferDoneAt) : NaN;
  const schedTime = entry.scheduledAt  ? Date.parse(entry.scheduledAt)  : NaN;

  const channel = normalizeChannel(entry.channel);
  let laterMs;
  if (channel === 'podcast') {
    const valid = [ytTime, bufTime].filter(t => !Number.isNaN(t));
    laterMs = valid.length ? Math.max(...valid) : schedTime;
  } else if (channel === 'tiktok') {
    const ttTime = entry.tiktokDoneAt ? Date.parse(entry.tiktokDoneAt) : NaN;
    laterMs = !Number.isNaN(ttTime) ? ttTime : schedTime;
  } else {
    laterMs = !Number.isNaN(ytTime) ? ytTime : schedTime;
  }

  return new Date(laterMs + CLEANUP_HOLD_MS);
}

async function runDiskCleanup() {
  const schedule = loadSchedule();
  const now = new Date();
  let anyDeleted = false;

  for (const [filename, entry] of Object.entries(schedule)) {
    if (entry.fileDeleted) continue;
    if (!shouldDeleteClip(entry, {
      deleteAfterUpload: DELETE_CLIPS_AFTER_UPLOAD,
      holdMs: CLEANUP_HOLD_MS,
      now,
      instagramEnabled: instagramConfigured(),
    })) continue;

    const filePath = resolveClipPath(filename);
    if (!fs.existsSync(filePath)) {
      // File already gone — just mark it so we don't re-check
      const s = loadSchedule();
      if (s[filename]) { s[filename].fileDeleted = true; saveSchedule(s); }
      continue;
    }

    try {
      fs.unlinkSync(filePath);
      const s = loadSchedule();
      if (s[filename]) {
        s[filename].fileDeleted = true;
        s[filename].deletedAt   = now.toISOString();
        saveSchedule(s);
      }
      console.log(`[cleanup] Deleted clip: ${filename}`);
      anyDeleted = true;
    } catch (err) {
      console.error(`[cleanup] Failed to delete clip ${filename}: ${err.message}`);
    }
  }

  // Source cleanup: once ALL clips in a batch are deleted, remove the source
  // downloads/ files (.mp4, .transcript.json, .clips.json).
  const byBatch = {};
  const freshSchedule = loadSchedule();
  for (const [filename, entry] of Object.entries(freshSchedule)) {
    if (!entry.batchId) continue;
    if (!byBatch[entry.batchId]) byBatch[entry.batchId] = [];
    byBatch[entry.batchId].push(entry);
  }

  for (const [batchId, entries] of Object.entries(byBatch)) {
    const allClipsDeleted = entries.every(e => e.fileDeleted);
    const allClipsRendered = entries.every(e => e.status);
    // Source videos are deleted immediately after clipping. Sweep leftovers
    // once every clip from the batch exists in the schedule.
    if (!allClipsDeleted && !allClipsRendered) continue;

    // Find the matching source file in downloads/ by slug-matching the stem
    let sourceBase = null;
    try {
      const files = fs.readdirSync(DOWNLOADS_DIR);
      for (const f of files) {
        if (!f.endsWith('.mp4')) continue;
        const stem = path.basename(f, '.mp4');
        if (safeNameSlug(stem) === batchId) { sourceBase = stem; break; }
      }
    } catch (err) {
      console.error(`[cleanup] Could not read downloads/ for batch ${batchId}: ${err.message}`);
      continue;
    }

    if (!sourceBase) continue; // source already deleted or never downloaded here

    for (const ext of ['.mp4', '.transcript.json', '.clips.json']) {
      const filePath = path.join(DOWNLOADS_DIR, sourceBase + ext);
      if (!fs.existsSync(filePath)) continue;
      try {
        fs.unlinkSync(filePath);
        console.log(`[cleanup] Deleted source file: ${sourceBase + ext}`);
      } catch (err) {
        console.error(`[cleanup] Failed to delete source ${sourceBase + ext}: ${err.message}`);
      }
    }
  }
}

function maybeRunDiskCleanup() {
  if (diskCleanupRunning) return;
  diskCleanupRunning = true;
  runDiskCleanup()
    .catch(err => console.error(`[cleanup] Unexpected error: ${err.message}`))
    .finally(() => { diskCleanupRunning = false; });
}

// ── Background scheduler ──────────────────────────────────────────────────────

function startScheduledYoutubeUpload() {
  if (youtubeUploadInFlight) return false;

  const now = new Date();
  const schedule = loadSchedule();
  const connectedIds = connectedYoutubeAccountIds();
  if (!connectedIds.size) return false;

  const skipFilenames = new Set();
  for (let attempt = 0; attempt < 25; attempt += 1) {
    const picked = pickNextYoutubeUpload(schedule, youtubeUploadState, now, { skipFilenames });
    if (!picked) return false;

    const { filename, entry, channel, probing, capProbe } = picked;
    if (isTiktokChannel(entry.channel) || isTiktokChannel(channel)) {
      skipFilenames.add(filename);
      continue;
    }
    if (schedulingInProgress.has(filename)) {
      skipFilenames.add(filename);
      continue;
    }
    if (clipBlockedForMetadataReview(entry) || clipBlockedForTopicFit(entry)) {
      skipFilenames.add(filename);
      continue;
    }

    const accountId = entry.accountId || resolveAccountIdForChannel(channel, connectedIds);
    if (!accountId || pausedAccounts.has(accountId) || !fs.existsSync(tokensFileFor(accountId))) {
      skipFilenames.add(filename);
      continue;
    }

    const filePath = resolveClipPath(filename);
    if (!fs.existsSync(filePath)) {
      const s = loadSchedule();
      if (s[filename]) {
        s[filename].status = 'failed';
        s[filename].error = 'File not found';
        saveSchedule(s);
      }
      skipFilenames.add(filename);
      continue;
    }

    youtubeUploadInFlight = filename;
    youtubeUploadState.inFlight = filename;
    if (probing && youtubeUploadState.channels[channel]) {
      youtubeUploadState.channels[channel].probing = true;
    }
    if (capProbe && youtubeUploadState.channels[channel]) {
      youtubeUploadState.channels[channel].lastCapProbeAt = now.toISOString();
    }
    noteProjectAttempt(youtubeUploadState, now);
    saveYoutubeUploadState();

    schedulingInProgress.add(filename);
    schedulingStartedAt.set(filename, Date.now());
    console.log(`[scheduler] Starting upload: ${filename} (account: ${accountId}, channel: ${channel}${probing ? ', probe' : ''})`);

    const s0 = loadSchedule();
    if (s0[filename]) {
      s0[filename].status = 'uploading';
      s0[filename].uploadStartedAt = now.toISOString();
      saveSchedule(s0);
    }

    const jobId = `sched-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    uploadJobs.set(jobId, { status: 'starting', percent: 0, filename });

    doUpload(jobId, filePath, filename, {
      title: entry.title || path.basename(filename, path.extname(filename)).replace(/_/g, ' '),
      description: entry.description || '',
      visibility: entry.visibility || 'public',
      accountId,
      channel,
    }).then(async () => {
      const job = uploadJobs.get(jobId);
      const s = loadSchedule();
      if (!s[filename]) return;

      if (job?.status === 'complete') {
        s[filename].status = 'done';
        if (job.videoId) s[filename].videoId = job.videoId;
        s[filename].ytDoneAt = new Date().toISOString();
        delete s[filename].error;
        delete s[filename].errorReason;
        delete s[filename].errorCode;
        delete s[filename].errorKind;
        delete s[filename].retryAt;
        delete s[filename].quotaDeferred;
        if (shouldDeleteClip(s[filename], {
          deleteAfterUpload: DELETE_CLIPS_AFTER_UPLOAD,
          holdMs: CLEANUP_HOLD_MS,
          now: new Date(),
          instagramEnabled: instagramConfigured(),
        })) {
          try {
            if (fs.existsSync(filePath)) fs.unlinkSync(filePath);
            s[filename].fileDeleted = true;
            s[filename].deletedAt = new Date().toISOString();
            console.log(`[cleanup] Deleted clip after confirmed post: ${filename}`);
          } catch (cleanupErr) {
            console.error(`[cleanup] Failed to delete posted clip ${filename}: ${cleanupErr.message}`);
          }
        }
        noteChannelSuccess(youtubeUploadState, channel, s, new Date());
        saveSchedule(s);
        saveYoutubeUploadState();
        console.log(`[scheduler] ${filename}: done`);
        scheduleSyncToGitHub(`${filename} done`);
        flushMemoryStore();
        refreshStoragePause();
        processQueue();
        if (entry.batchId) await checkAndCrossLink(entry.batchId);
        return;
      }

      const msg = job?.error || 'Upload failed';
      const kind = job?.errorKind || classifyYoutubeUploadError({
        message: msg,
        code: job?.errorCode,
        reason: job?.errorReason,
      });
      applyErrorDetails(s[filename], {
        message: msg,
        code: job?.errorCode,
        reason: job?.errorReason,
      }, kind);

      if (kind === 'channel_limit' || kind === 'quota') {
        s[filename].status = 'pending';
        const successes = successfulUploadsInWindow(s, channel, new Date()).length;
        const nextProbe = pauseChannelForLimit(youtubeUploadState, channel, {
          message: msg,
          code: job?.errorCode,
          reason: job?.errorReason || 'uploadLimitExceeded',
        }, new Date(), successes);
        s[filename].retryAt = nextProbe.toISOString();
        saveSchedule(s);
        saveYoutubeUploadState();
        appendAlert(`YouTube channel upload limit reached for ${channel} — paused until a single probe at ${nextProbe.toISOString()}`);
        console.warn(`[scheduler] uploadLimitExceeded for ${channel} — pausing channel until ${nextProbe.toISOString()}`);
        return;
      }
      if (kind === 'project_quota') {
        s[filename].status = 'pending';
        const resumeAt = pauseProjectForQuota(youtubeUploadState, {
          message: msg,
          code: job?.errorCode,
          reason: job?.errorReason || 'quotaExceeded',
        }, new Date());
        s[filename].retryAt = resumeAt.toISOString();
        saveSchedule(s);
        saveYoutubeUploadState();
        appendAlert(`YouTube project upload quota exceeded — pausing all channels until ${resumeAt.toISOString()}`);
        console.warn(`[scheduler] quotaExceeded — project uploads paused until ${resumeAt.toISOString()}`);
        return;
      }
      if (kind === 'auth') {
        pausedAccounts.add(accountId);
        s[filename].status = 'pending';
        saveSchedule(s);
        appendAlert(`YouTube account ${accountId} needs reconnect (invalid_grant / expired OAuth). Uploads for this channel are paused.`);
        console.error(`[scheduler] Auth failure for ${accountId} — paused channel uploads`);
        return;
      }
      if (kind === 'transient') {
        applyTransientRetry(s[filename], msg, new Date());
        saveSchedule(s);
        console.warn(`[scheduler] Transient error for ${filename} — will retry: ${msg}`);
        scheduleSyncToGitHub(`${filename} retry`);
        return;
      }

      s[filename].status = 'failed';
      saveSchedule(s);
      console.log(`[scheduler] ${filename}: failed`);
      scheduleSyncToGitHub(`${filename} failed`);
    }).finally(() => {
      schedulingInProgress.delete(filename);
      schedulingStartedAt.delete(filename);
      youtubeUploadInFlight = null;
      youtubeUploadState.inFlight = null;
      if (youtubeUploadState.channels[channel]) youtubeUploadState.channels[channel].probing = false;
      saveYoutubeUploadState();
      setImmediate(() => {
        try { startScheduledYoutubeUpload(); } catch (err) {
          console.error(`[scheduler] Follow-up upload skipped: ${err.message}`);
        }
      });
    });
    return true;
  }
  return false;
}

async function runScheduler() {
  if (schedulerTickRunning) return;
  schedulerTickRunning = true;
  try {
  const schedule = loadSchedule();
  const now = new Date();

  const DAILY_CAP_IG = dailyInstagramCap();  // Instagram/Buffer posts per channel per day (default 20)
  const todayStr = now.toISOString().slice(0, 10); // YYYY-MM-DD UTC
  const bufPostedToday  = {}; // { channel: count } for Buffer/Instagram posts
  for (const [, entry] of Object.entries(schedule)) {
    const ch = normalizeChannel(entry.channel);
    if (['uploading', 'done'].includes(entry.bufferStatus)) {
      const ts = entry.bufferDoneAt || entry.bufferStartedAt;
      if (ts && ts.slice(0, 10) === todayStr)
        bufPostedToday[ch] = (bufPostedToday[ch] || 0) + 1;
    }
  }

  startScheduledYoutubeUpload();


  // ── Instagram Reels (direct Graph API) ────────────────────────────────────
  // Independent of YouTube: a clip can post to Instagram even if the YouTube
  // upload is pending, uploading, done, or failed.
  if (instagramConfigured()) {
    const STALE_YT_MS = 30 * 60 * 1000;
    for (const [f, startedAt] of schedulingStartedAt) {
      if (Date.now() - startedAt > STALE_YT_MS) {
        console.warn(`[scheduler] Stale YT upload entry for "${f}" (${Math.round((Date.now() - startedAt) / 60000)} min) — resetting`);
        schedulingInProgress.delete(f);
        schedulingStartedAt.delete(f);
        const s = loadSchedule();
        if (s[f] && s[f].status === 'uploading') {
          s[f].status = 'pending';
          saveSchedule(s);
        }
      }
    }

    const igSchedule = loadSchedule();
    for (const [filename, entry] of Object.entries(igSchedule)) {
      if (isTiktokChannel(entry.channel)) continue;
      if (normalizeChannel(entry.channel) !== 'podcast' && process.env.INSTAGRAM_ALL_CHANNELS !== '1') continue;
      if (!instagramReady(entry, now)) continue;
      if (bufferInProgress.has(filename)) continue;
      if (clipBlockedForMetadataReview(entry) || clipBlockedForTopicFit(entry)) continue;

      const filePath = resolveClipPath(filename);
      const title    = entry.title || path.basename(filename, path.extname(filename)).replace(/_/g, ' ');
      const bufCh = normalizeChannel(entry.channel);

      if (!fs.existsSync(filePath)) {
        const s = loadSchedule();
        if (s[filename]) {
          s[filename].bufferStatus = 'failed';
          s[filename].bufferError  = 'File not found';
          saveSchedule(s);
        }
        continue;
      }
      if ((bufPostedToday[bufCh] || 0) >= DAILY_CAP_IG) continue;

      bufferInProgress.add(filename);
      bufPostedToday[bufCh] = (bufPostedToday[bufCh] || 0) + 1;
      const caption = buildInstagramCaption(title, entry);

      const s0 = loadSchedule();
      if (s0[filename]) {
        s0[filename].bufferStatus = 'uploading';
        s0[filename].bufferStartedAt = now.toISOString();
        saveSchedule(s0);
      }
      console.log(`[instagram] Posting: ${filename}`);

      doInstagramPost(filePath, filename, caption)
        .then((result) => {
          const s = loadSchedule();
          if (s[filename]) {
            s[filename].bufferStatus = 'done';
            s[filename].bufferDoneAt = new Date().toISOString();
            if (result?.updateId) s[filename].bufferPostId = result.updateId;
            delete s[filename].bufferRetry;
            delete s[filename].bufferRetryCount;
            delete s[filename].bufferRetryAt;
            if (shouldDeleteClip(s[filename], {
              deleteAfterUpload: DELETE_CLIPS_AFTER_UPLOAD,
              holdMs: CLEANUP_HOLD_MS,
              now: new Date(),
              instagramEnabled: instagramConfigured(),
            })) {
              try {
                const postedPath = resolveClipPath(filename);
                if (fs.existsSync(postedPath)) fs.unlinkSync(postedPath);
                s[filename].fileDeleted = true;
                s[filename].deletedAt = new Date().toISOString();
                console.log(`[cleanup] Deleted clip after confirmed post: ${filename}`);
              } catch (cleanupErr) {
                console.error(`[cleanup] Failed to delete posted clip ${filename}: ${cleanupErr.message}`);
              }
            }
            saveSchedule(s);
          }
          console.log(`[instagram] Done: ${filename}`);
          scheduleSyncToGitHub(`instagram done ${filename}`);
          flushMemoryStore();
          refreshStoragePause();
          processQueue();
        })
        .catch(err => {
          const msg = err.message || '';
          const kind = classifyUploadError(msg);
          const s = loadSchedule();
          if (s[filename]) {
            const retryCount = s[filename].bufferRetryCount || 0;
            if (kind === 'transient' && retryCount < 5) {
              s[filename].bufferRetry      = true;
              s[filename].bufferRetryCount = retryCount + 1;
              s[filename].bufferRetryAt    = new Date(Date.now() + Math.min(30 * 60 * 1000, 30000 * (2 ** retryCount))).toISOString();
              s[filename].bufferStatus     = 'pending';
              s[filename].bufferError      = msg.slice(0, 200);
              console.log(`[instagram] Transient error for "${filename}" — retry ${retryCount + 1}/5: ${msg}`);
            } else {
              s[filename].bufferStatus = 'failed';
              s[filename].bufferError  = msg.slice(0, 300);
              console.error(`[instagram] Failed "${filename}": ${s[filename].bufferError}`);
            }
            saveSchedule(s);
          }
          scheduleSyncToGitHub(`instagram failed ${filename}`);
        })
        .finally(() => bufferInProgress.delete(filename));
    }
  }

  maybePublishTiktok();
  maybeDiscoverTiktok();
  maybeRunPerformanceCollector();
  maybeRunConnectionCheck();
  maybeRunPipelineErrorCheck();
  maybeRunDiskCleanup();
  flushMemoryStore();
  if (pausedForStorage) {
    refreshStoragePause();
    if (!pausedForStorage) processQueue();
    else scheduleStorageRetry();
  }
  } finally {
    schedulerTickRunning = false;
  }
}

function loadTiktokState() {
  return loadJSON(TIKTOK_STATE_FILE, { processedVideoIds: [], warmupStartedAt: null });
}

function enqueueTiktokUrl(url, title) {
  const q = loadQueue();
  if (findDuplicateQueueItem(q, url)) return false;
  const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  q.queue.push({
    id, url, title: title || '', status: 'queued',
    channel: 'tiktok',
    skipCaptions: false,
    addedAt: new Date().toISOString(), startedAt: null,
    completedAt: null, clipsCount: 0, batchId: null, error: null,
  });
  saveQueue(q);
  writeQueueData();
  return true;
}

function maybeDiscoverTiktok() {
  if (!tiktokChannelEnabled()) return;
  if (tiktokBusy || queueBusy) return;
  if (Date.now() - lastTiktokDiscoveryAt < 30 * 60 * 1000) return;
  const work = tiktokWorkAllowed();
  if (!work.ok) {
    console.log(`[tiktok] Discovery paused: ${work.reason}`);
    return;
  }
  lastTiktokDiscoveryAt = Date.now();
  tiktokBusy = true;
  const proc = spawn(VENV_PYTHON, [TIKTOK_PIPELINE, '--discover'], { cwd: CONTENTOS_DIR });
  let stdout = '';
  proc.stdout.on('data', (chunk) => { stdout += chunk.toString(); });
  proc.stderr.on('data', (chunk) => process.stderr.write(chunk));
  proc.on('close', () => {
    tiktokBusy = false;
    try {
      const line = stdout.trim().split('\n').filter(Boolean).pop() || '{}';
      const payload = JSON.parse(line);
      const videos = payload.videos || [];
      let added = 0;
      for (const video of videos.slice(0, 3)) {
        if (tiktokDiskSnapshot().finishedUnposted >= MAX_FINISHED_CLIPS) break;
        if (enqueueTiktokUrl(video.url, video.title)) added += 1;
      }
      if (added) {
        console.log(`[tiktok] Queued ${added} Speed video(s)`);
        processQueue();
      }
    } catch (err) {
      console.error(`[tiktok] Discovery parse failed: ${err.message}`);
    }
  });
}

function maybePublishTiktok() {
  if (!tiktokPublishEnabled()) return;
  if (tiktokBusy) return;
  const state = loadTiktokState();
  if (!state.warmupStartedAt) return;
  const schedule = loadSchedule();
  const gate = canPublishTiktokNow(schedule, { startedAt: state.warmupStartedAt, now: new Date() });
  if (!gate.ok) return;

  const now = new Date();
  const due = Object.entries(schedule)
    .filter(([, entry]) => isTiktokChannel(entry.channel) && entry.status === 'pending')
    .filter(([, entry]) => !entry.scheduledAt || new Date(entry.scheduledAt) <= now)
    .filter(([, entry]) => !entry.retryAt || new Date(entry.retryAt) <= now)
    .sort((a, b) => String(a[1].scheduledAt || '').localeCompare(String(b[1].scheduledAt || '')));
  if (!due.length) return;

  const [filename, entry] = due[0];
  const filePath = resolveClipPath(filename);
  if (!fs.existsSync(filePath)) {
    const s = loadSchedule();
    if (s[filename]) {
      s[filename].status = 'failed';
      s[filename].error = 'File not found';
      saveSchedule(s);
    }
    return;
  }

  tiktokBusy = true;
  const s0 = loadSchedule();
  if (s0[filename]) {
    s0[filename].status = 'uploading';
    s0[filename].uploadStartedAt = now.toISOString();
    saveSchedule(s0);
  }
  console.log(`[tiktok] Publishing ${filename} to @yteditsss_`);

  const proc = spawn(VENV_PYTHON, [ZERNIO_POSTER, filePath, entry.description || entry.title || ''], {
    cwd: CONTENTOS_DIR,
  });
  let stdout = '';
  let stderr = '';
  proc.stdout.on('data', (chunk) => { stdout += chunk.toString(); });
  proc.stderr.on('data', (chunk) => { stderr += chunk.toString(); process.stderr.write(chunk); });
  proc.on('close', (code) => {
    tiktokBusy = false;
    let result = {};
    try { result = JSON.parse((stdout.trim().split('\n').filter(Boolean).pop()) || '{}'); } catch (_) { result = {}; }
    const s = loadSchedule();
    if (!s[filename]) return;
    if (code === 0 && result.ok) {
      s[filename].status = 'done';
      s[filename].tiktokDoneAt = new Date().toISOString();
      if (result.postId) s[filename].tiktokPostId = result.postId;
      delete s[filename].error;
      if (shouldDeleteClip(s[filename], {
        deleteAfterUpload: DELETE_CLIPS_AFTER_UPLOAD,
        holdMs: CLEANUP_HOLD_MS,
        now: new Date(),
        instagramEnabled: false,
      })) {
        try {
          if (fs.existsSync(filePath)) fs.unlinkSync(filePath);
          s[filename].fileDeleted = true;
          s[filename].deletedAt = new Date().toISOString();
          console.log(`[cleanup] Deleted TikTok clip after confirmed post: ${filename}`);
        } catch (cleanupErr) {
          console.error(`[cleanup] Failed to delete posted TikTok clip ${filename}: ${cleanupErr.message}`);
        }
      }
      saveSchedule(s);
      refreshStoragePause();
      processQueue();
      return;
    }
    const msg = result.error || stderr.slice(-200) || `poster exited ${code}`;
    s[filename].status = 'pending';
    s[filename].error = String(msg).slice(0, 300);
    s[filename].retryAt = new Date(Date.now() + 15 * 60 * 1000).toISOString();
    saveSchedule(s);
    console.error(`[tiktok] Publish failed closed: ${msg}`);
  });
}

let metadataReviewRunning = false;
let topicFitReviewRunning = false;
const TOPIC_FIT_REVIEW = path.join(CONTENTOS_DIR, 'review_pending_topic_fit.py');

function startPendingTopicFitReview() {
  if (process.env.TOPIC_FIT_REVIEW_ON_BOOT === '0') return;
  if (topicFitReviewRunning) return;
  topicFitReviewRunning = true;
  console.log('[topic-fit] Scoring pending clips and holding clear off-topic items');
  const proc = spawn(VENV_PYTHON, [TOPIC_FIT_REVIEW], {
    cwd: CONTENTOS_DIR,
    env: process.env,
  });
  proc.stdout.on('data', d => process.stdout.write(d));
  proc.stderr.on('data', d => process.stderr.write(d));
  proc.on('close', (code) => {
    topicFitReviewRunning = false;
    if (code === 0) {
      console.log('[topic-fit] Pending clip topic-fit review finished');
      scheduleSyncToGitHub('topic fit review');
    } else {
      console.error(`[topic-fit] Pending clip topic-fit review exited ${code}`);
    }
  });
}

function startPendingMetadataReview() {
  if (process.env.METADATA_REVIEW_ON_BOOT === '0') {
    startPendingTopicFitReview();
    return;
  }
  if (metadataReviewRunning) return;
  metadataReviewRunning = true;
  console.log('[metadata] Reviewing pending clip titles, descriptions, and burned-in hooks');
  const proc = spawn(VENV_PYTHON, [METADATA_REVIEW], {
    cwd: CONTENTOS_DIR,
    env: process.env,
  });
  proc.stdout.on('data', d => process.stdout.write(d));
  proc.stderr.on('data', d => process.stderr.write(d));
  proc.on('close', (code) => {
    metadataReviewRunning = false;
    if (code === 0) {
      console.log('[metadata] Pending clip review finished');
      scheduleSyncToGitHub('metadata review');
    } else {
      console.error(`[metadata] Pending clip review exited ${code}`);
    }
    startPendingTopicFitReview();
  });
}

// Check 5 s after startup then every 60 s
setTimeout(runScheduler, 5000);
setInterval(runScheduler, 60 * 1000);

// Start queue processor — picks up any pending items
setTimeout(processQueue, 3000);
// Correct pending metadata after boot. Published videos are left untouched.
setTimeout(startPendingMetadataReview, 8000);

// ── Start ─────────────────────────────────────────────────────────────────────

try { fs.mkdirSync(DATA_DIR, { recursive: true }); } catch (err) {
  console.error(`[disk] Could not create DATA_DIR: ${err.message}`);
}
try { fs.mkdirSync(CLIPS_BASE_DIR, { recursive: true }); } catch (err) {
  console.error(`[disk] Could not create CLIPS_BASE_DIR: ${err.message}`);
}
try { fs.mkdirSync(DOWNLOADS_DIR, { recursive: true }); } catch (err) {
  console.error(`[disk] Could not create DOWNLOADS_DIR: ${err.message}`);
}

process.on('uncaughtException', (err) => {
  if (isNoSpaceError(err)) {
    pausedForStorage = true;
    pauseReason = 'low disk space';
    console.error(`[disk] ENOSPC — staying up to recover: ${err.message}`);
    scheduleStorageRetry();
    return;
  }
  console.error(err);
  process.exit(1);
});

app.listen(PORT, '0.0.0.0', () => {
  const local = `http://localhost:${PORT}`;
  const pub   = PUBLIC_URL !== local ? `\n  Public URL  → ${PUBLIC_URL}` : '';
  console.log(`\n  ContentOS Dashboard → ${local}${pub}\n`);
});
