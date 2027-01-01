"""
ContentOS — paste a YouTube URL, get viral vertical clips.

Pipeline:
  1. Download  (yt-dlp)
  2. Transcribe (WhisperX)
  3. Analyze   (Claude API)
  4. Clip      (FFmpeg — cut + 9:16 crop)
"""

import sys
import os
import re
import time
import json
import datetime
import subprocess
import shutil
from pathlib import Path

DASHBOARD_DIR = Path(__file__).parent / "dashboard"

# Curated viral hashtags per channel niche — always guaranteed present in every
# clip's description, alongside the AI-generated topical tags and speaker hashtag.
CHANNEL_HASHTAGS = {
    "podcast":     ["#podcast", "#podcastclips", "#interview", "#viral", "#fyp"],
    "minddecoded": ["#mindset", "#psychology", "#facts", "#viral", "#fyp"],
    "founders":    ["#founders", "#startup", "#entrepreneur", "#viral", "#fyp"],
    "football":    ["#football", "#soccer", "#footballclips", "#viral", "#fyp"],
    "streamers":   ["#kick", "#streamer", "#gaming", "#twitch", "#viral", "#fyp"],
    "tiktok":      ["#IShowSpeed", "#Speed", "#fyp"],
}

# ── Step checks ──────────────────────────────────────────────────────────────

def _check_api_key() -> None:
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("Error: ANTHROPIC_API_KEY is not set.")
        print("  Run:  export ANTHROPIC_API_KEY='sk-ant-...'")
        sys.exit(1)


def _header(step: int, title: str) -> None:
    print(f"\n{'─' * 50}")
    print(f"  Step {step}: {title}")
    print(f"{'─' * 50}")


def _delete_source_enabled() -> bool:
    return os.environ.get("DELETE_SOURCE_AFTER_CLIP", "1").strip().lower() not in ("0", "false", "no")


def cleanup_source_download(video_path: str | None) -> None:
    """Drop the downloaded source MP4 and leftover download artifacts."""
    if not _delete_source_enabled():
        return
    try:
        if video_path and os.path.isfile(video_path):
            os.unlink(video_path)
            print(f"  Deleted source download: {os.path.basename(video_path)}")
        stem_base = os.path.splitext(video_path)[0] if video_path else None
        if stem_base:
            for extra in (
                video_path + ".part" if video_path else None,
                stem_base + ".transcript.json",
                stem_base + ".transcript.partial.json",
                stem_base + ".clips.json",
            ):
                if extra and os.path.isfile(extra):
                    os.unlink(extra)
    except OSError as exc:
        print(f"  Warning: could not delete source download ({exc})")
    try:
        from downloader import cleanup_download_artifacts
        leftovers = cleanup_download_artifacts()
        for name in leftovers:
            print(f"  Deleted leftover download: {name}")
    except Exception as exc:
        print(f"  Warning: could not sweep leftover downloads ({exc})")


# ── Main pipeline ─────────────────────────────────────────────────────────────

def run(url: str, model_size: str = "base", channel: str = "podcast", skip_captions: bool = False) -> list[str]:
    """
    Full pipeline: URL → list of output clip paths.

    Args:
        url:        YouTube URL
        model_size: WhisperX model ("tiny", "base", "small", "medium", "large-v2")
        channel:    Which channel this content belongs to ("podcast", "minddecoded", or "founders";
                    legacy "football" / "streamers" aliases still work) —
                    tags the resulting schedule entries so uploads route to the right account
    """
    from scheduler_queue import normalize_channel
    if normalize_channel(channel) == "tiktok":
        raise RuntimeError(
            "TikTok Speed clips use tiktok_speed.py and never enter the YouTube/podcast pipeline"
        )

    _check_api_key()
    total_start = time.time()
    video_path = None

    try:
        # ── 1. Download ───────────────────────────────────────────────────────────
        _header(1, "Download")
        from downloader import download_video
        video_path, video_meta = download_video(url)

        # ── 2. Transcribe ─────────────────────────────────────────────────────────
        _header(2, "Transcribe")
        from transcriber import transcribe
        transcript_path = transcribe(video_path, model_size=model_size)

        # ── 3. Analyze ────────────────────────────────────────────────────────────
        _header(3, "Find viral moments (Claude)")
        from analyzer import find_viral_clips, save_clips_json
        from topic_fit import source_channel_decision

        try:
            transcript_preview = json.loads(Path(transcript_path).read_text(encoding="utf-8"))
            preview_text = " ".join(
                (seg.get("text") or "").strip()
                for seg in (transcript_preview.get("segments") or [])[:80]
            )
        except Exception:
            preview_text = ""
        source_text = " ".join([
            str(video_meta.get("title") or ""),
            str(video_meta.get("uploader") or ""),
            preview_text,
        ])
        source_fit = source_channel_decision(source_text, channel)
        if source_fit["action"] == "reassign":
            print(
                f"  Source fits {source_fit['channel']} better than {normalize_channel(channel)} "
                f"— routing this episode to {source_fit['channel']}"
            )
            channel = source_fit["channel"]
        elif source_fit["hold"]:
            print(
                f"  Source looks off-topic for {normalize_channel(channel)} "
                f"({source_fit['reason']}). Clips will be scored individually and held if needed."
            )

        clips = find_viral_clips(transcript_path, channel=channel)

        if not clips:
            print("\nNo viral clips found. Try a longer video with more varied content.")
            return []

        from clipper import process_clips
        from metadata_guard import attach_transcript_excerpts, ground_clip_hooks

        try:
            transcript = json.loads(Path(transcript_path).read_text(encoding="utf-8"))
            attach_transcript_excerpts(clips, transcript)
            ground_clip_hooks(clips)
        except Exception as exc:
            print(f"  Warning: could not ground clip hooks ({exc})")

        clips_json_path = save_clips_json(clips, transcript_path)

        # ── 4. Cut + crop + captions ──────────────────────────────────────────
        _header(4, "Cut, crop to 9:16, burn captions")
        output_paths = process_clips(
            video_path, clips_json_path, transcript_path, channel=channel, skip_captions=skip_captions,
        )

        # ── 5. Generate titles & schedule uploads ────────────────────────────────
        if output_paths:
            _header(5, "Generate titles & schedule uploads")
            metadata = _generate_metadata(output_paths, clips, video_path, video_meta, channel)
            _schedule_clips(output_paths, clips, metadata, channel)

        # ── 6. Sync to GitHub so Vercel dashboard reflects new clips ─────────────
        if output_paths:
            _header(6, "Sync clip data to GitHub")
            _sync_to_github(f"{len(output_paths)} clip(s) from {os.path.basename(video_path)}")

        # ── Summary ───────────────────────────────────────────────────────────────
        elapsed = time.time() - total_start
        mins, secs = divmod(int(elapsed), 60)

        print(f"\n{'═' * 50}")
        print(f"  Done in {mins}m {secs}s — {len(output_paths)} clip(s) ready")
        print(f"{'═' * 50}")
        for path in output_paths:
            print(f"  {path}")

        return output_paths
    except Exception as exc:
        from disk_guard import STORAGE_PAUSE_EXIT_CODE, StoragePause, is_no_space_error
        if isinstance(exc, StoragePause) or is_no_space_error(exc):
            print(f"CONTENTOS_STORAGE_PAUSE: {exc}")
            cleanup_source_download(video_path)
            sys.exit(STORAGE_PAUSE_EXIT_CODE)
        raise
    finally:
        # Source downloads are large. Delete them after success AND after a
        # transcription/analysis/clipping failure so retries do not fill /data.
        cleanup_source_download(video_path)


def _is_git_work_tree(start: Path) -> bool:
    current = start.resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return True
    return False


def _sync_to_github(label: str = "update") -> None:
    """
    Write clips-data.json from current state/schedule/clips, then git push
    so the Vercel dashboard reads fresh data from GitHub.
    """
    if os.environ.get("SYNC_TO_GITHUB", "1").strip().lower() in ("0", "false", "no"):
        return
    try:
        from paths import clips_base_dir, data_dir
        clips_dir     = clips_base_dir()
        state_file    = data_dir() / "state.json"
        sched_file    = data_dir() / "schedule.json"
        thumbs_dir    = DASHBOARD_DIR / "public" / "thumbnails"
        out_file      = DASHBOARD_DIR / "public" / "clips-data.json"

        state         = json.loads(state_file.read_text())     if state_file.exists()     else {}
        schedule      = json.loads(sched_file.read_text())     if sched_file.exists()     else {}

        # Clips live in clips/podcast/, clips/minddecoded/, and clips/founders/.
        # Legacy football/streamers folders and the flat clips/ dir are still scanned.
        mp4_paths = []
        for sub in ("podcast", "minddecoded", "founders", "football", "streamers", "tiktok", "."):
            d = clips_dir / sub if sub != "." else clips_dir
            if d.exists():
                mp4_paths.extend(d.glob("*.mp4"))
        seen_names = set()

        clips = []
        for mp4 in sorted(mp4_paths, key=lambda p: p.name):
            fn = mp4.name
            if fn in seen_names:
                continue
            seen_names.add(fn)
            stem = mp4.stem
            s    = state.get(fn, {})
            sch  = schedule.get(fn) or {}
            pending = sch.get("status") in ("pending", "uploading")
            clips.append({
                "filename":      fn,
                "status":        s.get("status", "ready"),
                "youtubeId":     s.get("youtubeId", ""),
                "scheduledAt":   sch.get("scheduledAt") if pending else None,
                "scheduleStatus": sch.get("status") or None,
                "title":         sch.get("title", ""),
                "channel":       sch.get("channel") or s.get("channel") or "podcast",
                "thumbnailPath": f"/thumbnails/{stem}.jpg" if (thumbs_dir / f"{stem}.jpg").exists() else None,
            })

        from json_io import atomic_write_json
        atomic_write_json(out_file, {
            "lastUpdated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "clips": clips,
        })

        if not _is_git_work_tree(DASHBOARD_DIR):
            return

        subprocess.run(
            ["git", "add", "public/clips-data.json", "public/thumbnails/"],
            cwd=str(DASHBOARD_DIR), capture_output=True,
        )
        r = subprocess.run(
            ["git", "commit", "-m", f"sync: {label}"],
            cwd=str(DASHBOARD_DIR), capture_output=True, text=True,
        )
        if "nothing to commit" not in r.stdout + r.stderr:
            subprocess.run(["git", "push"], cwd=str(DASHBOARD_DIR), capture_output=True)
            print(f"  → Synced to GitHub ({len(clips)} clips)")
    except Exception as exc:
        print(f"  ⚠ GitHub sync skipped: {exc}")


def _generate_metadata(
    output_paths: list[str], clips: list[dict], video_path: str, video_meta: dict, channel: str,
    clip_label: str = "clip",
) -> dict[str, dict]:
    """
    Call Claude once to generate viral titles and descriptions for all clips.
    Returns {filename: {title, description}}.

    clip_label must match whatever process_clips() was called with, so the
    numeric index embedded in each filename maps back to the right clip data.
    """
    import json
    import re
    import anthropic
    from scheduler_queue import normalize_channel

    # Prefer the real YouTube title over the filesystem-sanitized filename when available.
    video_title = video_meta.get("title") or os.path.splitext(os.path.basename(video_path))[0].replace("_", " ")
    video_uploader = video_meta.get("uploader") or ""
    # Truncate — descriptions can run to thousands of chars (links, sponsor blocks,
    # timestamps); the guest/speaker is almost always named in the first paragraph.
    video_description = (video_meta.get("description") or "")[:500]

    channel_hashtags = CHANNEL_HASHTAGS.get(normalize_channel(channel), CHANNEL_HASHTAGS["podcast"])
    channel_hashtags_str = " ".join(channel_hashtags)

    # Map each output path to its clip data via the numeric index in the filename (_clip01_, etc.)
    path_clip_pairs: list[tuple[str, dict]] = []
    for path in output_paths:
        filename = os.path.basename(path)
        m = re.search(rf"_{re.escape(clip_label)}(\d+)_", filename)
        idx = int(m.group(1)) - 1 if m else None
        clip_data = clips[idx] if idx is not None and idx < len(clips) else {}
        path_clip_pairs.append((filename, clip_data))

    clips_block = "\n".join(
        (
            f'Clip {i + 1}: Hook="{c.get("title", "")}" | Reason="{c.get("reason", "")}"\n'
            f'Transcript excerpt: "{(c.get("transcript_excerpt") or "")[:1200]}"'
        )
        for i, (_, c) in enumerate(path_clip_pairs)
    )

    leading_tag = "#Shorts, then "
    strategist_line = "You are a viral YouTube Shorts content strategist."
    from metadata_guard import ACCURACY_RULES

    prompt = f"""{strategist_line}

Source video: "{video_title}"
Uploader/Channel: "{video_uploader}"
Description: "{video_description}"

Use the source video fields only to identify the show. Do NOT treat the source title, source description, or outside news as evidence of what happens in a clip. Each clip's transcript excerpt is the source of truth.

{ACCURACY_RULES}

{clips_block}

For EACH clip generate:
- title: 60–100 chars, punchy, curiosity-driven, expert/authority framing when relevant. Include 1–2 relevant emojis naturally within the title to match the content's tone (e.g. 🔥 for bold claims, 😱 for shocking reveals, 💪 for motivation, 🧠 for insight) — tasteful, not random or excessive. The title must accurately reflect THIS clip's transcript excerpt.
- description: 2 sentences that tease without spoiling. Open with 1 relevant emoji that matches the clip's tone. No hashtags in the description text. Describe only what this clip's transcript supports. If the clip contains a joke, hypothetical, or quote, say so instead of stating it as fact.
- speaker_hashtag: a single lowercase hashtag for the person actually named or speaking in THIS clip's transcript (e.g. "#taylorswift"). Do not infer a speaker from the source title alone. No spaces or punctuation besides the leading #. If no individual speaker can be confidently identified from the clip transcript, return "".
- topical_hashtags: an array of 6–10 hashtags specific to this clip's transcript (e.g. "#Entrepreneurship", "#PersonalBrand", "#StartupLife") — do NOT include the channel hashtags ({channel_hashtags_str}){' or #Shorts' if leading_tag else ''}, and do not repeat the speaker_hashtag. Do not add hashtags that imply a death, crime, or personal failing unless the clip transcript supports that topic.

Reply ONLY with a valid JSON array in the same order as the clips:
[{{"title":"...","description":"...","speaker_hashtag":"...","topical_hashtags":["...","..."]}},...]"""

    base_tags = ["#Shorts"] + channel_hashtags
    fallback = [
        {
            "title": c.get("title", "") or os.path.splitext(fn)[0].replace("_", " ")[:80],
            "description": "",
            "speaker_hashtag": "",
            "topical_hashtags": [],
        }
        for fn, c in path_clip_pairs
    ]

    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
        )
        text = re.sub(r"```(?:json)?|```", "", response.content[0].text).strip()
        metadata_list = json.loads(text)
    except Exception as exc:
        print(f"  Warning: metadata generation failed ({exc}) — using defaults")
        metadata_list = fallback

    result: dict[str, dict] = {}
    from metadata_guard import ensure_grounded_fields, grounded_hashtags
    for (filename, clip_data), meta in zip(path_clip_pairs, metadata_list):
        title = (meta.get("title") or "").strip()
        description = (meta.get("description") or "").strip()
        excerpt = (clip_data.get("transcript_excerpt") or "").strip()
        from metadata_guard import description_needs_fill, fallback_description
        if excerpt and description_needs_fill(description):
            description = fallback_description(excerpt)
        if excerpt:
            grounded, issues = ensure_grounded_fields(
                {
                    "title": title,
                    "description": description,
                    "hook": clip_data.get("title") or "",
                    "speaker_hashtag": meta.get("speaker_hashtag") or "",
                    "topical_hashtags": meta.get("topical_hashtags") or [],
                },
                excerpt,
                rewrite=True,
            )
            if issues:
                print(f"  Grounded metadata for {filename}: {'; '.join(issues[:3])}")
            title = (grounded.get("title") or title).strip()
            description = (grounded.get("description") or description).strip()
            meta["speaker_hashtag"] = grounded.get("speaker_hashtag") or meta.get("speaker_hashtag") or ""
            meta["topical_hashtags"] = grounded_hashtags(
                excerpt, grounded.get("topical_hashtags") or meta.get("topical_hashtags") or [],
            )
        # Normalize whatever Claude returned into a clean #hashtag token (strip spaces/punctuation).
        speaker_tag = re.sub(r"[^a-zA-Z0-9]", "", meta.get("speaker_hashtag") or "")
        speaker_hashtag = f"#{speaker_tag}" if speaker_tag else ""

        # Normalize topical hashtags from the dedicated field Claude returns.
        # Exclude any that Claude accidentally duplicated from channel/speaker tags.
        exclude = {t.lower() for t in base_tags + ([speaker_hashtag] if speaker_hashtag else [])}
        topical_hashtags = [
            f"#{re.sub(r'[^a-zA-Z0-9]', '', t)}"
            for t in (meta.get("topical_hashtags") or [])
            if re.sub(r"[^a-zA-Z0-9]", "", t) and f"#{re.sub(r'[^a-zA-Z0-9]', '', t).lower()}" not in exclude
        ]

        # Build the full hashtag line for the YouTube description.
        required_tags = base_tags + ([speaker_hashtag] if speaker_hashtag else [])
        all_hashtags = list(dict.fromkeys(required_tags + topical_hashtags))
        description = description + "\n\n" + " ".join(all_hashtags)

        result[filename] = {
            "title": title,
            "description": description,
            "speaker_hashtag": speaker_hashtag,
            "topical_hashtags": topical_hashtags,
        }

    print(f"  Generated metadata for {len(result)} clip(s):")
    for meta in result.values():
        print(f"    {meta['title'][:72]}")

    return result


def _schedule_clips(
    output_paths: list[str], clips: list[dict], metadata: dict[str, dict], channel: str = "podcast",
    clip_label: str = "clip", schedule_path: str | None = None,
) -> None:
    """Queue clips onto a per-channel daily posting schedule (see
    scheduler_queue.py): up to the per-channel YouTube cap per calendar day,
    spread across the posting window, FIFO after whatever's already queued.

    clip_label must match whatever process_clips() was called with, so the
    numeric index embedded in each filename maps back to the right clip data.
    """
    import json
    import re

    from scheduler_queue import allocate_slots, daily_cap_yt, normalize_channel

    channel = normalize_channel(channel)

    from paths import schedule_file as default_schedule_file
    from json_io import atomic_write_json, load_json

    schedule_file = schedule_path or str(default_schedule_file())
    try:
        with open(schedule_file, "r", encoding="utf-8") as f:
            schedule = json.load(f)
    except FileNotFoundError:
        schedule = {}
    except json.JSONDecodeError as exc:
        # File exists but won't parse — could be a mid-write race with the
        # dashboard server (fs.writeFileSync there isn't atomic). Never treat
        # this the same as "file doesn't exist yet": silently falling back to
        # {} here would mean the json.dump() below overwrites the whole file
        # with just this run's clips, wiping out everything already queued.
        corrupt_copy = f"{schedule_file}.corrupt"
        shutil.copy(schedule_file, corrupt_copy)
        raise RuntimeError(
            f"{schedule_file} exists but is not valid JSON ({exc}) — refusing to overwrite it. "
            f"Unreadable copy saved to {corrupt_copy} for inspection."
        ) from exc

    if not output_paths:
        return

    # Stable batch ID derived from the video stem of the first clip
    first_name = os.path.basename(output_paths[0])
    m_batch = re.match(rf"^(.+?)_{re.escape(clip_label)}\d+", first_name)
    batch_id = m_batch.group(1) if m_batch else os.path.splitext(first_name)[0][:50]

    pending_filenames: list[str] = []
    pending_meta: dict[str, dict] = {}
    for i, clip_path in enumerate(output_paths):
        filename = os.path.basename(clip_path)
        if schedule.get(filename, {}).get("status") in ("uploading", "done"):
            continue

        m_idx = re.search(rf"_{re.escape(clip_label)}(\d+)_", filename)
        clip_index = int(m_idx.group(1)) if m_idx else (i + 1)

        clip_data = clips[clip_index - 1] if 0 <= clip_index - 1 < len(clips) else {}
        meta = metadata.get(filename, {})
        title = meta.get("title") or clip_data.get("title", "") or os.path.splitext(filename)[0].replace("_", " ")[:80]
        description = meta.get("description") or ""
        excerpt = clip_data.get("transcript_excerpt") or ""
        from metadata_guard import description_needs_fill, fallback_description
        if excerpt and description_needs_fill(description):
            description = fallback_description(excerpt)
            if description:
                description = description + "\n\n#Shorts"

        pending_filenames.append(filename)
        pending_meta[filename] = {
            "title": title,
            "description": description,
            "clip_index": clip_index,
            "speaker_hashtag": meta.get("speaker_hashtag", ""),
            "topical_hashtags": meta.get("topical_hashtags", []),
            "hook_title": clip_data.get("hookTitle") or clip_data.get("title", ""),
            "transcript_excerpt": clip_data.get("transcript_excerpt", ""),
            "channel": clip_data.get("channel") or channel,
            "topic_fit_score": clip_data.get("topicFitScore"),
            "topic_fit_hold": bool(clip_data.get("topicFitHold")),
            "topic_fit_reason": clip_data.get("topicFitReason") or "",
            "topic_fit_action": clip_data.get("topicFitAction") or "keep",
            "topic_fit_reassigned_from": clip_data.get("topicFitReassignedFrom"),
        }

    if not pending_filenames:
        print("  No new clips to schedule.")
        return

    # Allocate per destination channel so reassigned clips join the right queue.
    slots = {}
    by_channel: dict[str, list[str]] = {}
    for filename in pending_filenames:
        dest = normalize_channel(pending_meta[filename].get("channel") or channel)
        by_channel.setdefault(dest, []).append(filename)
    for dest, names in by_channel.items():
        slots.update(allocate_slots(schedule, dest, names))

    newly_scheduled: list[tuple[str, datetime.datetime, int]] = []
    for filename in pending_filenames:
        scheduled_at = slots[filename]
        meta = pending_meta[filename]
        schedule[filename] = {
            "scheduledAt": scheduled_at.isoformat(),
            "title": meta["title"],
            "description": meta["description"],
            "speakerHashtag": meta["speaker_hashtag"],
            "topicalHashtags": meta["topical_hashtags"],
            "visibility": "public",
            "status": "pending",
            "bufferStatus": "pending",
            "batchId": batch_id,
            "clipIndex": meta["clip_index"],
            "channel": normalize_channel(meta.get("channel") or channel),
            "hookTitle": meta.get("hook_title", ""),
            "transcriptExcerpt": meta.get("transcript_excerpt", ""),
            "metadataReviewedAt": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "metadataGuardVersion": 1,
            "hookNeedsReview": False,
            "topicFitScore": meta.get("topic_fit_score"),
            "topicFitHold": bool(meta.get("topic_fit_hold")),
            "topicFitReason": meta.get("topic_fit_reason") or "",
            "topicFitAction": meta.get("topic_fit_action") or "keep",
            "topicFitVersion": 1,
        }
        if meta.get("topic_fit_reassigned_from"):
            schedule[filename]["topicFitReassignedFrom"] = meta["topic_fit_reassigned_from"]
        newly_scheduled.append((filename, scheduled_at, meta["clip_index"]))

    try:
        atomic_write_json(schedule_file, schedule)
    except OSError as exc:
        print(f"  Warning: could not write schedule — {exc}")
        return

    print(f"  {len(newly_scheduled)} clip(s) queued (max {daily_cap_yt()}/day/channel, batch: {batch_id}):")
    for filename, at, idx in sorted(newly_scheduled, key=lambda x: x[2]):
        local_at = at.astimezone()
        print(f"  Clip {idx:02d}: {local_at.strftime('%b %d %I:%M %p')}")


DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://localhost:3000")


# ── CLI ───────────────────────────────────────────────────────────────────────

def _usage() -> None:
    print("Usage: python contentos.py <youtube_url> [options]")
    print()
    print("Options:")
    print("  --model   <size>   WhisperX model: tiny, base, small, medium, large-v2")
    print("                     (default: base — faster; use small/medium for accuracy)")
    print()
    print("Example:")
    print("  python contentos.py 'https://youtu.be/dQw4w9WgXcQ' --model small")
    print()
    print("Claude picks high-quality clips scaled to episode length")
    print("(CLIPS_PER_HOUR / CLIPS_MAX_COUNT), without padding weak moments.")
    print()
    print("Requires: ANTHROPIC_API_KEY environment variable")


if __name__ == "__main__":
    args = sys.argv[1:]

    if not args or args[0] in ("-h", "--help"):
        _usage()
        sys.exit(0)

    url = args[0]
    model_size = "base"
    channel = "podcast"
    skip_captions = False

    i = 1
    while i < len(args):
        flag = args[i]
        if flag == "--model" and i + 1 < len(args):
            model_size = args[i + 1]
            i += 2
        elif flag == "--channel" and i + 1 < len(args):
            channel = args[i + 1]
            i += 2
        elif flag == "--skip-captions":
            skip_captions = True
            i += 1
        else:
            print(f"Unknown argument: {flag}")
            _usage()
            sys.exit(1)

    run(url, model_size=model_size, channel=channel, skip_captions=skip_captions)
