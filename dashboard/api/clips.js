// Vercel serverless function — reads clips-data.json from GitHub.
// ContentOS pushes this file automatically after each run and each upload.
// When GITHUB_TOKEN is set, requests are authenticated so a private repo works.
const { fetchRepoFile } = require('./githubFetch');

const FILE_PATH = 'dashboard/public/clips-data.json';

module.exports = async function handler(req, res) {
  try {
    const resp = await fetchRepoFile(FILE_PATH);

    if (resp.status === 404) {
      return res.json([]);
    }

    if (!resp.ok) throw new Error(`GitHub returned ${resp.status}`);

    const data = await resp.json();
    res.setHeader('Cache-Control', 'no-store');
    res.json(Array.isArray(data.clips) ? data.clips : []);
  } catch (err) {
    res.status(503).json({
      error: 'Could not read clips data from GitHub',
      detail: err.message,
      hint: 'Clips data syncs to GitHub after each ContentOS run or YouTube upload.',
    });
  }
};
