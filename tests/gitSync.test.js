'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { hasGitMetadata } = require('../dashboard/lib/gitSync');

describe('git sync repo detection', () => {
  it('returns false when the directory is not inside a git work tree', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-nogit-'));
    try {
      assert.equal(hasGitMetadata(dir), false);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it('returns true when a parent directory contains .git', () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-git-'));
    const nested = path.join(root, 'dashboard');
    fs.mkdirSync(nested);
    fs.mkdirSync(path.join(root, '.git'));
    try {
      assert.equal(hasGitMetadata(nested), true);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  });
});
