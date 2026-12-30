'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const {
  isDownloadArtifact,
  isProtectedDataFile,
  sweepDownloads,
  sweepStaleJsonTemps,
  postedClipsReadyToDelete,
  isUnscheduledClip,
  clipStillNeeded,
} = require('../dashboard/lib/mediaCleanup');

describe('mediaCleanup', () => {
  it('treats partial and sidecar downloads as disposable, but not credentials', () => {
    assert.equal(isDownloadArtifact('episode.mp4'), true);
    assert.equal(isDownloadArtifact('episode.mp4.part'), true);
    assert.equal(isDownloadArtifact('episode.f137.mp4'), true);
    assert.equal(isDownloadArtifact('episode.ytdl'), true);
    assert.equal(isDownloadArtifact('episode.transcript.json'), true);
    assert.equal(isProtectedDataFile('yt-tokens-abc.json'), true);
    assert.equal(isProtectedDataFile('schedule.json'), true);
    assert.equal(isDownloadArtifact('yt-cookies.txt'), false);
    assert.equal(isDownloadArtifact('schedule.json'), false);
  });

  it('sweeps leftover downloads and leaves protected files alone', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-dl-'));
    fs.writeFileSync(path.join(dir, 'show.mp4.part'), 'partial');
    fs.writeFileSync(path.join(dir, 'show.mp4'), 'source');
    fs.writeFileSync(path.join(dir, 'show.transcript.json'), '{}');
    fs.writeFileSync(path.join(dir, 'yt-cookies.txt'), 'cookie');
    fs.writeFileSync(path.join(dir, 'schedule.json'), '{}');

    const deleted = sweepDownloads(dir).sort();
    assert.deepEqual(deleted, ['show.mp4', 'show.mp4.part', 'show.transcript.json']);
    assert.equal(fs.existsSync(path.join(dir, 'yt-cookies.txt')), true);
    assert.equal(fs.existsSync(path.join(dir, 'schedule.json')), true);
  });

  it('does not delete clips that are waiting, failed, or unscheduled', () => {
    const schedule = {
      'waiting.mp4': { status: 'pending', channel: 'podcast' },
      'uploading.mp4': { status: 'uploading', channel: 'founders' },
      'failed.mp4': { status: 'failed', channel: 'minddecoded' },
      'posted.mp4': { status: 'done', channel: 'podcast', bufferStatus: 'pending' },
    };
    const ready = postedClipsReadyToDelete(schedule, {
      deleteAfterUpload: true,
      holdMs: 0,
      instagramEnabled: false,
    });
    assert.deepEqual(ready, ['posted.mp4']);
    assert.equal(clipStillNeeded(schedule['waiting.mp4']), true);
    assert.equal(clipStillNeeded(schedule['failed.mp4']), true);
    assert.equal(isUnscheduledClip('manual.mp4', schedule, {}), true);
    assert.equal(isUnscheduledClip('waiting.mp4', schedule, {}), false);
  });

  it('keeps podcast clips until Instagram succeeds when Instagram is enabled', () => {
    const schedule = {
      'podcast.mp4': { status: 'done', channel: 'podcast', bufferStatus: 'pending' },
    };
    assert.deepEqual(postedClipsReadyToDelete(schedule, { instagramEnabled: true }), []);
    assert.deepEqual(postedClipsReadyToDelete(schedule, { instagramEnabled: false }), ['podcast.mp4']);
  });

  it('removes stale JSON temp files from the data directory', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-data-'));
    fs.writeFileSync(path.join(dir, '.queue.json.1.tmp'), '{');
    fs.writeFileSync(path.join(dir, 'queue.json'), '{"queue":[]}');
    const deleted = sweepStaleJsonTemps(dir);
    assert.deepEqual(deleted, ['.queue.json.1.tmp']);
    assert.equal(fs.existsSync(path.join(dir, 'queue.json')), true);
  });
});
