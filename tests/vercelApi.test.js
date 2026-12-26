'use strict';

const { describe, it, beforeEach, afterEach } = require('node:test');
const assert = require('node:assert/strict');

function mockRes() {
  return {
    statusCode: 200,
    headers: {},
    body: null,
    setHeader(k, v) { this.headers[k] = v; },
    status(code) { this.statusCode = code; return this; },
    json(payload) { this.body = payload; return this; },
  };
}

describe('Vercel API handlers', () => {
  const originalFetch = global.fetch;
  const originalToken = process.env.GITHUB_TOKEN;

  beforeEach(() => {
    delete process.env.GITHUB_TOKEN;
  });

  afterEach(() => {
    global.fetch = originalFetch;
    if (originalToken == null) delete process.env.GITHUB_TOKEN;
    else process.env.GITHUB_TOKEN = originalToken;
    for (const key of Object.keys(require.cache)) {
      if (key.includes('/dashboard/api/')) delete require.cache[key];
    }
  });

  it('reads clips from the public raw URL when no token is set', async () => {
    let seenUrl = '';
    let seenAuth = '';
    global.fetch = async (url, opts) => {
      seenUrl = String(url);
      seenAuth = opts.headers.Authorization || '';
      return {
        status: 200,
        ok: true,
        json: async () => ({ clips: [{ filename: 'a.mp4' }] }),
      };
    };
    const handler = require('../dashboard/api/clips');
    const res = mockRes();
    await handler({}, res);
    assert.match(seenUrl, /raw\.githubusercontent\.com/);
    assert.equal(seenAuth, '');
    assert.deepEqual(res.body, [{ filename: 'a.mp4' }]);
  });

  it('authenticates GitHub API requests when GITHUB_TOKEN is set', async () => {
    process.env.GITHUB_TOKEN = 'ghp_test_token';
    let seenUrl = '';
    let seenAuth = '';
    global.fetch = async (url, opts) => {
      seenUrl = String(url);
      seenAuth = opts.headers.Authorization || '';
      return {
        status: 200,
        ok: true,
        json: async () => ({ queue: [{ id: 'q1' }] }),
        text: async () => '',
      };
    };
    const handler = require('../dashboard/api/queue');
    const res = mockRes();
    await handler({}, res);
    assert.match(seenUrl, /api\.github\.com\/repos\/RV2929\/ContentOS\/contents/);
    assert.equal(seenAuth, 'Bearer ghp_test_token');
    assert.deepEqual(res.body, { queue: [{ id: 'q1' }] });
  });

  it('parses performance.jsonl through the authenticated path', async () => {
    process.env.GITHUB_TOKEN = 'ghp_test_token';
    global.fetch = async () => ({
      status: 200,
      ok: true,
      text: async () => '{"filename":"a.mp4","platform":"youtube","views":1,"date":"2026-12-26"}\n',
    });
    const handler = require('../dashboard/api/performance');
    const res = mockRes();
    await handler({}, res);
    assert.equal(res.body.length, 1);
    assert.equal(res.body[0].views, 1);
  });
});
