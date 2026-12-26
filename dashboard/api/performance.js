// Vercel serverless function — reads performance.jsonl from GitHub and returns
// only the most recent row per (filename, platform) combination.
// When GITHUB_TOKEN is set, requests are authenticated so a private repo works.
const { fetchRepoFile } = require('./githubFetch');

const FILE_PATH = 'dashboard/performance.jsonl';

module.exports = async function handler(req, res) {
  try {
    const resp = await fetchRepoFile(FILE_PATH);

    if (resp.status === 404) {
      return res.json([]);
    }

    if (!resp.ok) throw new Error(`GitHub returned ${resp.status}`);

    const text = await resp.text();
    const latest = new Map();
    for (const line of text.split('\n')) {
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

    res.setHeader('Cache-Control', 'no-store');
    res.json(Array.from(latest.values()));
  } catch (err) {
    res.status(503).json({
      error: 'Could not read performance data from GitHub',
      detail: err.message,
      hint: 'Performance data syncs to GitHub after the daily collector runs.',
    });
  }
};
