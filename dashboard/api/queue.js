// Vercel serverless function — reads queue-data.json from GitHub.
// Local server pushes this file after every queue status change.
// When GITHUB_TOKEN is set, requests are authenticated so a private repo works.
const { fetchRepoFile } = require('./githubFetch');

const FILE_PATH = 'dashboard/public/queue-data.json';

module.exports = async function handler(req, res) {
  try {
    const resp = await fetchRepoFile(FILE_PATH);
    if (resp.status === 404) return res.json({ queue: [] });
    if (!resp.ok) throw new Error(`GitHub returned ${resp.status}`);
    const data = await resp.json();
    res.setHeader('Cache-Control', 'no-store');
    res.json(data && Array.isArray(data.queue) ? data : { queue: [] });
  } catch (err) {
    res.status(503).json({ queue: [], error: err.message });
  }
};
