'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { loadJSON, saveJSON } = require('../dashboard/lib/jsonStore');

describe('atomic JSON writes', () => {
  it('writes via rename and leaves valid JSON', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-json-'));
    const file = path.join(dir, 'schedule.json');
    saveJSON(file, { 'clip.mp4': { status: 'pending' } });
    assert.deepEqual(loadJSON(file, {}), { 'clip.mp4': { status: 'pending' } });
    saveJSON(file, { 'clip.mp4': { status: 'done' } });
    assert.equal(loadJSON(file, {})['clip.mp4'].status, 'done');
    const leftovers = fs.readdirSync(dir).filter((name) => name.endsWith('.tmp'));
    assert.deepEqual(leftovers, []);
  });
});
