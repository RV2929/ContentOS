'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const {
  isStaticMirrorHost,
  computeReadonly,
} = require('../dashboard/public/dashboardMode');

describe('dashboard read-only mode', () => {
  it('treats Vercel mirror hosts as static', () => {
    assert.equal(isStaticMirrorHost('clipperz29-amber.vercel.app'), true);
    assert.equal(isStaticMirrorHost('contentos.vercel.app'), true);
    assert.equal(isStaticMirrorHost('localhost'), false);
    assert.equal(isStaticMirrorHost('contentos.up.railway.app'), false);
  });

  it('keeps localhost, Railway, and self-hosted Express dashboards interactive', () => {
    assert.equal(computeReadonly({ hostname: 'localhost', healthAvailable: true }), false);
    assert.equal(computeReadonly({ hostname: '127.0.0.1', healthAvailable: true }), false);
    assert.equal(computeReadonly({ hostname: 'contentos.up.railway.app', healthAvailable: true }), false);
    assert.equal(computeReadonly({ hostname: 'dashboard.example.com', healthAvailable: true }), false);
  });

  it('is read-only on Vercel mirrors or when /api/health is unavailable', () => {
    assert.equal(computeReadonly({ hostname: 'clipperz29-amber.vercel.app', healthAvailable: true }), true);
    assert.equal(computeReadonly({ hostname: 'localhost', healthAvailable: false }), true);
    assert.equal(computeReadonly({ hostname: 'contentos.up.railway.app', healthAvailable: false }), true);
  });
});
