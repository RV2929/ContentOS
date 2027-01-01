# ContentOS

ContentOS turns a YouTube URL into vertical clips, schedules them, and posts to YouTube Shorts and Instagram Reels. The worker runs on Linux (including Railway) with no Mac, Cloudflare tunnel, or Buffer dependency.

## Pipeline

1. Queue a URL (`POST /api/queue`)
2. Download with `yt-dlp`
3. Transcribe on CPU (`faster-whisper` by default, WhisperX if installed). Episodes longer than `TRANSCRIBE_CHUNK_SECONDS` (default 12 minutes) are decoded and transcribed in overlapping chunks so 2–3 hour podcasts stay within Railway memory.
4. Pick viral moments with Claude
5. Cut 9:16 clips, burn captions, write titles that stay faithful to each clip transcript
6. Scheduler uploads due clips to YouTube and publishes Instagram Reels through Meta's Graph API

Channels: `podcast` → Clipperz29 (`@Clipperz29`), `minddecoded` → MindDecoded29 (`@MindDecoded29x`), `founders` → Founders29x (`@Founders29x`). Legacy keys `football` and `streamers` still route to MindDecoded29 and Founders29x. Founders branding uses Founders29x. `tiktok` is a separate @yteditsss_ channel for IShowSpeed clips and never posts to YouTube or Instagram.

New renders burn one channel watermark in the top-left corner and use that channel's follow line. Already-rendered pending clips keep the old burned-in `@Clipperz29` marks until they are posted; descriptions and follow lines can still be corrected without re-rendering.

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
| `DELETE_SOURCE_AFTER_CLIP` | `1` (default) deletes the source download after clipping, including failed, partial, and interrupted downloads |
| `YT_DAILY_CAP` / `DAILY_UPLOAD_CAP` | YouTube uploads per channel per rolling 24 hours. Default `10` |
| `YT_DAILY_CAP_PODCAST` / `YT_DAILY_CAP_MINDDECODED` / `YT_DAILY_CAP_FOUNDERS` | Optional per-channel YouTube caps. Override the shared default when a channel's real limit differs |
| `YT_PROJECT_DAILY_CAP` | Shared Google Cloud `videos.insert` attempts per Pacific day. Default `100` |
| `DELETE_CLIPS_AFTER_UPLOAD` | `1` (default) deletes a clip `.mp4` after every enabled platform succeeds. Instagram is required only when `IG_USER_ID` and `IG_ACCESS_TOKEN` are set |
| `CLEANUP_HOLD_MS` | Extra delay before clip deletion. Default `0` |
| `DISK_MIN_FREE_BYTES` / `DISK_RESUME_FREE_BYTES` | Pause new downloads/rendering below the free-space floor (default 1.5 GiB) and resume after the higher watermark (default 1.75 GiB). Queued URLs stay queued |
| `CLIP_CRF` | x264 CRF for vertical clips. Default `26` |
| `TRANSCRIBER` | `faster-whisper` or `whisperx` |
| `WHISPER_COMPUTE_TYPE` | e.g. `int8` on CPU |
| `TRANSCRIBE_CHUNK_SECONDS` | Chunk length for long transcriptions. Default `720` |
| `TRANSCRIBE_CHUNK_OVERLAP` | Overlap between transcription chunks. Default `8` |
| `CLIPS_MIN_COUNT` / `CLIPS_MAX_COUNT` / `CLIPS_PER_HOUR` | Clip ceiling scales with episode length. Defaults `3` / `20` / `10`. Weak clips are not added to fill a quota |
| `FONT_PATH` / `FONTS_DIR` / `FONT_NAME` | Override caption/watermark fonts |
| `HOOK_TITLE_SECONDS` | How long the top hook title stays on screen. Default `3` |
| `GITHUB_TOKEN` | Vercel dashboard token for reading a private GitHub repo |
| `SYNC_TO_GITHUB` | `1` (default) lets the worker commit dashboard JSON. Set `0` to disable git sync |
| `CONTENTOS_PYTHON` | Python interpreter for the pipeline and posters |
| `TIKTOK_CHANNEL_ENABLED` | `1` starts automatic Speed discovery and clip generation. Default off |
| `TIKTOK_PUBLISH_ENABLED` | `1` allows Zernio publishing. Default off |
| `TIKTOK_HANDLE` | Locked TikTok handle. Default `yteditsss_` |
| `ZERNIO_API_KEY` | Zernio API key (`sk_…`) |
| `ZERNIO_TIKTOK_ACCOUNT_ID` | Optional Zernio account id. Publishing still verifies the handle |

Local credential files (`yt-credentials.json`, `yt-tokens-<accountId>.json`) still work when the matching env vars are unset.

## Railway

Do **not** treat this README as a production deploy. Use it when you are ready to host the worker.

1. Create a Railway service from this repo. The image is built from `Dockerfile`.
2. Attach a persistent volume at `/data`. `railway.json` documents the Docker build, start command, and `/api/health` check. `.railway/railway.ts` declares the volume mount for Railway Infrastructure as Code.
3. Set the env vars above. Railway provides `RAILWAY_PUBLIC_DOMAIN`; `start.sh` turns that into `VIDEO_BASE_URL=https://<domain>` so Instagram can fetch clips with no tunnel.
4. Put YouTube tokens and Instagram credentials in Railway variables, not in git.

The volume keeps clips, downloads, and schedule state across deploys. Source videos and leftover partial downloads are deleted as soon as they are no longer needed, and rendered clips are deleted after successful uploads. If free space is low, the worker keeps the URL queue intact, pauses downloading/rendering, and resumes automatically after posting frees space. `/api/health` reports disk usage, whether processing is paused for storage, YouTube pause state for the shared project quota and each channel, and per-channel topic-fit counts (`pending`, `onTopic`, `held`, `reassigned`, `unscored`, `missingDescription`). The process still starts when the volume is full so posting and cleanup can recover.

## YouTube upload pacing

All three channels share one Google Cloud project. The scheduler uploads **one video at a time**, rotates Clipperz29 → MindDecoded29 → Founders29x, and spaces each channel across a rolling 24 hours (about every 144 minutes at the default cap of 10).

- `uploadLimitExceeded` pauses **that channel only**. Remaining clips stay pending. After a cooldown the scheduler probes with a single upload.
- `quotaExceeded` pauses **every channel** until just after the next midnight in `America/Los_Angeles`.
- Quota and channel-limit errors never mark a clip permanently failed. Original YouTube messages, reasons, and codes are saved on the schedule entry.
- Only genuine network and rate-limit errors retry with backoff.

On boot, leftover `quotaDeferred` clips are respread instead of waiting for 00:05 GMT, and clips that failed only because of quota or upload limits return to `pending`.

## Instagram Reels

Buffer is no longer the default Instagram path. The scheduler:

1. Creates a `REELS` container with the public HTTPS clip URL
2. Polls until `status_code=FINISHED`
3. Publishes the container

Instagram posting is independent of YouTube. A failed or in-flight YouTube upload does not skip the Reel.

`POST /api/upload/instagram` publishes one clip. `POST /api/upload/buffer` is kept as an alias and uses the same Graph API path.

## Queue

`POST /api/queue` with `{ "url", "channel", "skipCaptions" }` rejects duplicate YouTube IDs that are already queued or processed. Failed items can be submitted again. When a public YouTube title is available, the worker scores it against Clipperz29, MindDecoded29, and Founders29x and reassigns the job if another channel is a clearly better fit.

The worker still runs one job at a time. When several channels are waiting, it rotates Clipperz29 → MindDecoded29 → Founders29x → @yteditsss_ so a long podcast does not starve the other channels. If a job is killed by a signal (`exited null (signal SIGKILL)` and similar), the queue records the signal and retries that item once.

## TikTok Speed channel

The `@yteditsss_` channel clips only finished videos from IShowSpeed's own YouTube channels (`UCWsDFcIhY2DBi3GB5uykGXA`, `UC2bW_AY9BlbYLGJSXAbjS4Q`, `UCd09ztChTkJ9dlY6RLawSog`). It reads heatmap, chapter, and caption metadata, then downloads short sections only. Clips are 15–35 seconds, vertical, with a white title box, colour emoji, and bold captions. There is no Clipperz watermark. Captions credit IShowSpeed.

Publishing goes through Zernio and stays locked to `@yteditsss_`. The worker re-reads the connected account before every post and fails closed on a mismatch. Warmup uses Europe/London time: days 1–3 post 3/day, days 4–7 post 4/day, days 8–10 post 6/day, days 11–14 post 8/day, then 10/day. Missed slots are skipped.

This channel keeps at most 10 finished clips and aims to stay under about 230 MB peak. Unposted clips are never deleted. Posted clips are deleted only after Zernio reports a confirmed publication. When the YouTube pipeline is paused for disk, TikTok work can still run if the small-channel floors hold.

Generate three review clips without posting:

```bash
python3 tiktok_speed.py --samples 3
```

Sample generation uses the TikTok disk floors, not the 1.5 GiB YouTube pause. It can run while a podcast download has left about 1.2 GiB free, as long as the ~230 MB peak and 256 MB safety floor still hold.

Connect Zernio on the free tier (2 accounts included):

1. Create a Zernio account and an API key.
2. Connect only the TikTok account `@yteditsss_`.
3. Set `ZERNIO_API_KEY`, `TIKTOK_HANDLE=yteditsss_`, and optionally `ZERNIO_TIKTOK_ACCOUNT_ID`.
4. Leave `TIKTOK_PUBLISH_ENABLED` unset until the sample clips look right.
5. Set `TIKTOK_CHANNEL_ENABLED=1` to start discovery.
6. Set `TIKTOK_PUBLISH_ENABLED=1` only when you want live posts.

## Captions

Word captions sit in the lower blurred 9:16 band so they do not collide with subtitles already burned into the source. Pass `skipCaptions: true` (or `--skip-captions`) to burn only the short hook title. The hook title is shown for the first ~3 seconds. Titles, hooks, descriptions, and hashtags are checked against the clip transcript so jokes, hypotheticals, and quotes are not rewritten as news that a real person died or as unattributed claims about a real person.

After deploy, the worker automatically reviews pending, unposted clips: it corrects title/description/hashtag metadata from each clip transcript, fills descriptions that are only hashtags, leaves published videos unchanged, never deletes clips, and never changes which channel a clip posts to during metadata review. Burned-in hooks that cannot be rewritten without re-rendering are flagged with `hookNeedsReview` and held from auto-posting. The review transcribes one short clip at a time and deletes temp audio so it stays within the 5 GB volume. A separate topic-fit pass then scores pending clips, holds clear off-topic items, and reassigns clips that clearly belong on another ContentOS channel. A single trailing emoji on the hook is rasterised with Noto Color Emoji and overlaid by FFmpeg, because libass does not reliably paint colour emoji on Linux. The same emoji can appear beside the caption band while a highlighted keyword from the hook is spoken.

Clip selection prefers standalone 20–50s moments that start on a complete spoken line, and caps every new clip at 60s. Stronger on-topic clips post first, still within the existing ~10/day/channel YouTube cap.

## YouTube downloads on cloud IPs

Datacenter hosts often hit YouTube's bot check. The Railway image installs Deno, Node 22, and `yt-dlp[default]` so YouTube's `n` challenge can be solved. Set `YT_COOKIES_B64` and/or `YT_PROXY` when the host is still blocked. The bgutil PO-token plugin is installed but stays disabled unless `BGUTIL_POT_URL` or `YT_POT_PROVIDER_URL` points at a running provider.

## Tests

```bash
python3 -m pytest tests -q
node --test tests/*.test.js
```

## Dashboard (Vercel)

`dashboard/api/clips.js`, `queue.js`, and `performance.js` read GitHub. Set `GITHUB_TOKEN` in Vercel so those functions can read a private repo.
