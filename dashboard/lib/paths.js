'use strict';

const fs = require('fs');
const path = require('path');

const DASHBOARD_DIR = path.join(__dirname, '..');
const CONTENTOS_DIR = path.join(DASHBOARD_DIR, '..');

function envPath(name) {
  const raw = (process.env[name] || '').trim();
  return raw ? path.resolve(raw) : null;
}

function dataDir() {
  return envPath('DATA_DIR') || DASHBOARD_DIR;
}

function clipsBaseDir() {
  const env = envPath('CLIPS_BASE_DIR');
  if (env) return env;
  const home = process.env.HOME || '';
  const legacy = home ? path.join(home, 'Desktop', 'ContentOS', 'clips') : null;
  if (legacy && fs.existsSync(legacy)) return legacy;
  return path.join(CONTENTOS_DIR, 'clips');
}

function downloadsDir() {
  return envPath('DOWNLOADS_DIR') || path.join(CONTENTOS_DIR, 'downloads');
}

function pythonBin() {
  if (process.env.CONTENTOS_PYTHON) return process.env.CONTENTOS_PYTHON;
  const venv = path.join(CONTENTOS_DIR, 'venv', 'bin', 'python');
  if (fs.existsSync(venv)) return venv;
  return 'python3';
}

function publicBaseUrl(port) {
  const explicit = (process.env.VIDEO_BASE_URL || process.env.PUBLIC_URL || '').replace(/\/$/, '');
  if (explicit) return explicit;
  const railway = (process.env.RAILWAY_PUBLIC_DOMAIN || '').trim();
  if (railway) return `https://${railway.replace(/^https?:\/\//, '')}`;
  return `http://localhost:${port}`;
}

module.exports = {
  DASHBOARD_DIR,
  CONTENTOS_DIR,
  dataDir,
  clipsBaseDir,
  downloadsDir,
  pythonBin,
  publicBaseUrl,
};
