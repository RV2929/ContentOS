'use strict';

const OWNER = process.env.GITHUB_OWNER || 'RV2929';
const REPO = process.env.GITHUB_REPO || 'ContentOS';
const REF = process.env.GITHUB_REF || 'main';

function githubHeaders() {
  const headers = {
    'User-Agent': 'contentos-dashboard',
    'Cache-Control': 'no-cache',
  };
  const token = (process.env.GITHUB_TOKEN || '').trim();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
    headers.Accept = 'application/vnd.github.raw';
  }
  return headers;
}

function rawUrl(filePath) {
  return `https://raw.githubusercontent.com/${OWNER}/${REPO}/${REF}/${filePath}`;
}

function apiUrl(filePath) {
  return `https://api.github.com/repos/${OWNER}/${REPO}/contents/${filePath}?ref=${encodeURIComponent(REF)}`;
}

async function fetchRepoFile(filePath, { timeoutMs = 8000 } = {}) {
  const token = (process.env.GITHUB_TOKEN || '').trim();
  const url = token ? apiUrl(filePath) : rawUrl(filePath);
  const resp = await fetch(url, {
    headers: githubHeaders(),
    signal: AbortSignal.timeout(timeoutMs),
  });
  return resp;
}

module.exports = { fetchRepoFile, githubHeaders, rawUrl, apiUrl };
