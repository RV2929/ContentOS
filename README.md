# ContentOS

ContentOS turns a YouTube URL into vertical clips, schedules them, and posts to YouTube Shorts and Instagram Reels. The worker runs on Linux (including Railway) with no Mac, Cloudflare tunnel, or Buffer dependency.

## Pipeline

1. Queue a URL (`POST /api/queue`)
2. Download with `yt-dlp`
3. Transcribe on CPU (`faster-whisper` by default, WhisperX if installed)
4. Pick viral moments with Claude
5. Cut 9:16 clips, burn captions, write titles
6. Scheduler uploads due clips to YouTube and publishes Instagram Reels through Meta's Graph API

Channels: `podcast` → Clipperz29, `minddecoded` → MindDecoded29, `founders` → Founders29x. Legacy keys `football` and `streamers` still route to MindDecoded29 and Founders29x.

## Local run

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cd dashboard && npm install && cd ..
cp .env.example .env   # fill in secrets
bash run.sh 'https://youtu.be/VIDEO_ID' --channel podcast
cd dashboard && npm start
```

`run.sh` uses bash and `python3` (or `venv/bin/python` when present).

## Environment variables

| Variable | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Clip analysis and titles |
| `PORT` | Dashboard / clip server port (Railway sets this) |
| `DATA_DIR` | Runtime JSON (`schedule.json`, `queue.json`, tokens). Default: `dashboard/` |
| `CLIPS_BASE_DIR` | Rendered clips root. Default: `./clips` (legacy Mac Desktop path is used only if it already exists) |
| `DOWNLOADS_DIR` | Source downloads. Default: `./downloads` |
| `PUBLIC_URL` / `VIDEO_BASE_URL` | Public HTTPS origin. Instagram fetches `VIDEO_BASE_URL/clips/<file>` |
| `YT_CLIENT_ID` / `YT_CLIENT_SECRET` | YouTube OAuth client (or `dashboard/yt-credentials.json`) |
| `YT_CREDENTIALS_JSON` | Full OAuth client JSON, written to `DATA_DIR` on boot if the file is missing |
| `YT_TOKENS_JSON` | `{ "<accountId>": { ...tokens } }` map, written per account if missing |
| `IG_USER_ID` | Instagram professional account id |
| `IG_ACCESS_TOKEN` | Instagram Graph API token with content publishing |
| `YT_COOKIES_B64` | Optional base64 Netscape cookies for YouTube bot checks |
| `YT_COOKIES_FILE` | Optional path to a cookies file |
| `YT_PROXY` | Optional proxy URL for yt-dlp |
| `BGUTIL_POT_URL` | Optional bgutil HTTP provider URL. The plugin stays disabled unless this or `YT_POT_PROVIDER_URL` is set |
| `YT_POT_PROVIDER_URL` | Alias for `BGUTIL_POT_URL` |
| `YT_PLAYER_CLIENT` | Optional comma-separated yt-dlp YouTube player clients |
| `DELETE_SOURCE_AFTER_CLIP` | `1` (default) deletes the source download after clipping, including failed transcription/analysis/clipping runs |
| `YT_DAILY_CAP` / `DAILY_UPLOAD_CAP` | YouTube uploads per channel per day. Default `20` |
| `DELETE_CLIPS_AFTER_UPLOAD` | `1` (default) deletes a clip `.mp4` after every enabled platform succeeds |
| `CLEANUP_HOLD_MS` | Extra delay before clip deletion. Default `0` |
| `TRANSCRIBER` | `faster-whisper` or `whisperx` |
| `WHISPER_COMPUTE_TYPE` | e.g. `int8` on CPU |
| `FONT_PATH` / `FONTS_DIR` / `FONT_NAME` | Override caption/watermark fonts |
| `HOOK_TITLE_SECONDS` | How long the top hook title stays on screen. Default `3` |
| `GITHUB_TOKEN` | Vercel dashboard token for reading a private GitHub repo |
| `SYNC_TO_GITHUB` | `1` (default) lets the worker commit dashboard JSON. Set `0` to disable git sync |
| `CONTENTOS_PYTHON` | Python interpreter for the pipeline and posters |

Local credential files (`yt-credentials.json`, `yt-tokens-<accountId>.json`) still work when the matching env vars are unset.

## Railway

Do **not** treat this README as a production deploy. Use it when you are ready to host the worker.

1. Create a Railway service from this repo. The image is built from `Dockerfile`.
2. Attach a persistent volume at `/data`. `railway.json` documents the Docker build, start command, and `/api/health` check. `.railway/railway.ts` declares the volume mount for Railway Infrastructure as Code.
3. Set the env vars above. Railway provides `RAILWAY_PUBLIC_DOMAIN`; `start.sh` turns that into `VIDEO_BASE_URL=https://<domain>` so Instagram can fetch clips with no tunnel.
4. Put YouTube tokens and Instagram credentials in Railway variables, not in git.

The volume keeps clips, downloads, and schedule state across deploys. Source videos are deleted after clipping and also after a failed transcription, analysis, or clipping run, and rendered clips are deleted after successful uploads, so disk usage stays small.

## Instagram Reels

Buffer is no longer the default Instagram path. The scheduler:

1. Creates a `REELS` container with the public HTTPS clip URL
2. Polls until `status_code=FINISHED`
3. Publishes the container

Instagram posting is independent of YouTube. A failed or in-flight YouTube upload does not skip the Reel.

`POST /api/upload/instagram` publishes one clip. `POST /api/upload/buffer` is kept as an alias and uses the same Graph API path.

## Queue

`POST /api/queue` with `{ "url", "channel", "skipCaptions" }` rejects duplicate YouTube IDs that are already queued or processed. Failed items can be submitted again.

## Captions

Word captions sit in the lower blurred 9:16 band so they do not collide with subtitles already burned into the source. Pass `skipCaptions: true` (or `--skip-captions`) to burn only the short hook title. The hook title is shown for the first ~3 seconds.

## YouTube downloads on cloud IPs

Datacenter hosts often hit YouTube's bot check. The Railway image installs Deno, Node 22, and `yt-dlp[default]` so YouTube's `n` challenge can be solved. Set `YT_COOKIES_B64` and/or `YT_PROXY` when the host is still blocked. The bgutil PO-token plugin is installed but stays disabled unless `BGUTIL_POT_URL` or `YT_POT_PROVIDER_URL` points at a running provider.

## Tests

```bash
python3 -m pytest tests -q
node --test tests/*.test.js
```

## Dashboard (Vercel)

`dashboard/api/clips.js`, `queue.js`, and `performance.js` read GitHub. Set `GITHUB_TOKEN` in Vercel so those functions can read a private repo.
