"""
Step 3 — Analyze a transcript with Claude and identify viral clip candidates.
Reads a .transcript.json file and returns a list of {start, end, reason} dicts.
"""

import sys
import os
import json
import re
import time
import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request

from clip_boundaries import (
    CLIPS_MAX_DURATION,
    CLIPS_MIN_DURATION,
    CLIPS_PREFERRED_MAX,
    refine_clip_candidates,
)
from topic_fit import decide_topic_fit


def _build_transcript_text(transcript: dict) -> str:
    """Flatten WhisperX segments into a timestamped plain-text block for Claude."""
    lines = []
    for seg in transcript.get("segments", []):
        start = seg.get("start", 0)
        end = seg.get("end", 0)
        text = seg.get("text", "").strip()
        if text:
            lines.append(f"[{start:.2f}s – {end:.2f}s] {text}")
    return "\n".join(lines)


def _total_duration(transcript: dict) -> float:
    segs = transcript.get("segments", [])
    if not segs:
        return 0.0
    return segs[-1].get("end", 0.0)


def _excerpt_for_range(transcript: dict, start: float, end: float) -> str:
    """Flatten transcript segments overlapping [start, end] into a plain-text excerpt.

    Used to ground commentary generation in what was actually said in a specific
    clip, rather than just its title/reason.
    """
    lines = []
    for seg in transcript.get("segments", []):
        s = seg.get("start", 0)
        e = seg.get("end", 0)
        text = seg.get("text", "").strip()
        if text and e > start and s < end:
            lines.append(text)
    return " ".join(lines)


DEFAULT_CLIPS_MIN_COUNT = 3
DEFAULT_CLIPS_MAX_COUNT = 20
DEFAULT_CLIPS_PER_HOUR = 10
DEFAULT_CLIP_GAP_SECONDS = 12.0


def _positive_number_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def clip_limits_for_duration(duration_s: float) -> tuple[int, int]:
    """
    Scale the clip ceiling with episode length.

    The minimum stays a quality floor, not a quota: Claude may still return
    fewer clips when the episode does not contain enough strong moments.
    """
    min_count = int(_positive_number_env("CLIPS_MIN_COUNT", DEFAULT_CLIPS_MIN_COUNT))
    max_count = int(_positive_number_env("CLIPS_MAX_COUNT", DEFAULT_CLIPS_MAX_COUNT))
    per_hour = _positive_number_env("CLIPS_PER_HOUR", DEFAULT_CLIPS_PER_HOUR)
    if max_count < min_count:
        max_count = min_count
    hours = max(float(duration_s) / 3600.0, 1.0 / 6.0)
    scaled = int(round(hours * per_hour))
    ceiling = max(min_count, min(max_count, max(scaled, min_count)))
    return min_count, ceiling


def _normalise_title(title: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", (title or "").upper())


def select_distinct_clips(clips: list[dict], max_count: int, gap_s: float | None = None) -> list[dict]:
    """Drop overlapping, too-close, or duplicate-title clips, then cap the list."""
    gap = DEFAULT_CLIP_GAP_SECONDS if gap_s is None else float(gap_s)
    ranked = sorted(clips, key=lambda c: (float(c.get("start", 0.0)), float(c.get("end", 0.0))))
    kept: list[dict] = []
    seen_titles: set[str] = set()
    for clip in ranked:
        start = float(clip.get("start", 0.0))
        end = float(clip.get("end", 0.0))
        title_key = _normalise_title(clip.get("title", ""))
        if title_key and title_key in seen_titles:
            print(f"  Skipping clip {start:.1f}–{end:.1f}s (duplicate title)")
            continue
        conflict = False
        for prev in kept:
            prev_start = float(prev["start"])
            prev_end = float(prev["end"])
            overlaps = start < prev_end and end > prev_start
            too_close = start < prev_end + gap and end > prev_start - gap
            if overlaps or too_close:
                conflict = True
                break
        if conflict:
            print(f"  Skipping clip {start:.1f}–{end:.1f}s (overlaps or sits too close to another clip)")
            continue
        kept.append(clip)
        if title_key:
            seen_titles.add(title_key)
    if len(kept) <= max_count:
        return kept
    if max_count == 1:
        return kept[:1]
    # Keep coverage across the episode instead of only the earliest moments.
    picked = []
    last_index = len(kept) - 1
    for i in range(max_count):
        idx = round(i * last_index / (max_count - 1))
        clip = kept[idx]
        if clip not in picked:
            picked.append(clip)
    return picked


def _channel_brief(channel: str | None) -> str:
    from scheduler_queue import normalize_channel
    key = normalize_channel(channel)
    briefs = {
        "podcast": (
            "Clipperz29 covers combat sports, fighters, athletes, discipline, and current "
            "rivalries or drama. Prefer present-day feuds and stakes over old-school nostalgia. "
            "Football and unrelated celebrity stories are off-topic."
        ),
        "minddecoded": (
            "MindDecoded29 covers psychology, relationships, manipulation, and parenting. "
            "Prefer clips that stand alone as a clear human insight."
        ),
        "founders": (
            "Founders29x covers AI, money, business, and founders. Prefer clips about building, "
            "capital, products, or decisions. Film-director stories and military nostalgia are off-topic."
        ),
    }
    return briefs.get(key, briefs["podcast"])


def find_viral_clips(transcript_path: str, channel: str = "podcast") -> list[dict]:
    """
    Send the transcript to Claude and get back viral clip candidates.
    Claude decides how many clips to return, scaled to episode length,
    only including moments that genuinely have viral potential.

    Returns a list of dicts:
        [{"start": float, "end": float, "reason": str}, ...]
    """
    with open(transcript_path, "r", encoding="utf-8") as f:
        transcript = json.load(f)

    transcript_text = _build_transcript_text(transcript)
    total_dur = _total_duration(transcript)
    min_count, max_count = clip_limits_for_duration(total_dur)
    print(f"Clip ceiling for {total_dur:.0f}s episode: {min_count}–{max_count} (quality over quota)")

    if not transcript_text.strip():
        print("⚠ Transcript appears empty — no clips to find.")
        return []

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env

    system_prompt = (
        "You are a senior short-form video editor who has grown multiple accounts to millions "
        "of followers on TikTok, Instagram Reels, and YouTube Shorts. You have a sharp eye for "
        "what makes people stop scrolling: unexpected insights, raw emotion, a story with stakes, "
        "a counterintuitive claim, a moment of genuine humour, or a line so quotable it gets "
        "screenshotted. You are ruthlessly selective — you would rather return three killer clips "
        "than ten mediocre ones."
    )

    user_prompt = f"""Below is a word-level transcript from a video. Total duration: {total_dur:.1f}s.

---
{transcript_text}
---

Channel brief: {_channel_brief(channel)}

Your task: identify every moment in this video that has genuine viral potential as a short-form vertical clip (9:16) for this channel.

Criteria for inclusion (a clip must meet AT LEAST ONE):
- Opens with an irresistible hook that makes you need to keep watching
- Contains a surprising, counterintuitive, or little-known insight
- Has strong raw emotion — joy, anger, vulnerability, or awe
- Tells a tight story with a clear setup and payoff
- Delivers a line so quotable or provocative it would get screenshotted or shared
- Contains humour that lands naturally (not forced)

Rules:
- Each clip must be {CLIPS_MIN_DURATION:.0f}–{CLIPS_MAX_DURATION:.0f} seconds long. Prefer {CLIPS_MIN_DURATION:.0f}–{CLIPS_PREFERRED_MAX:.0f} seconds.
- Start on a strong complete spoken line. Do not start mid-sentence.
- End on a finished thought. Keep the clip standalone.
- Only pick moments that fit the channel brief above. Skip off-topic stories even if they are dramatic.
- Timestamps must be within 0 – {total_dur:.1f}s.
- Do NOT overlap clips.
- Return between {min_count} and {max_count} clips when the episode actually contains that many strong moments. Only include a clip if it genuinely clears the bar above — do not pad to hit the minimum or the maximum.
- Longer episodes may support more clips, but every clip must still be a distinct moment. Do not split one story into near-duplicate clips.
- Be selective: a shorter list of strong clips is better than a longer list of weak ones.
- The title must be literally true and directly grounded in what is actually said or shown within this specific clip's transcript. Do not invent metaphors, comparisons, analogies, or claims that were not actually made. Punchy, bold, ALL-CAPS framing is encouraged — misrepresenting what happens in the clip is not, even if it would get more clicks. This applies to every platform the clip is posted to (YouTube, Instagram, TikTok) and matters for policy compliance, not just tone.
  Example — a clip where someone describes a stressful 14-hour flight delay:
    Good: "STRANDED AT THE AIRPORT FOR 14 HOURS"     (true — this is what's actually said)
    Bad:  "THE FLIGHT DELAY NASA TRIED TO COVER UP"  (invents a claim never made in the clip)
- Jokes, hypotheticals, and quotes must stay jokes, hypotheticals, and quotes. Do not turn them into claims that a real person died, or into statements that a real person did something. Only attribute a statement or topic to a speaker when this clip's transcript supports that attribution. Generic lines like "everybody dies" or funeral jokes are not a death announcement.

Respond ONLY with valid JSON — no markdown fences, no explanation outside the JSON.
Format:
[
  {{
    "start": <float seconds>,
    "end": <float seconds>,
    "title": "<punchy hook title, 5 words max, ALL CAPS, optional single trailing emoji that matches the moment, must accurately reflect the clip's actual content — see rules above>",
    "reason": "<one sentence: what makes this moment viral>"
  }},
  ...
]"""

    print("Submitting batch request to Claude (Batch API — 50% cost reduction)…")
    batch = client.messages.batches.create(
        requests=[
            Request(
                custom_id="viral-clips",
                params=MessageCreateParamsNonStreaming(
                    model="claude-sonnet-5",
                    max_tokens=20000,
                    thinking={"type": "adaptive"},
                    system=system_prompt,
                    messages=[{"role": "user", "content": user_prompt}],
                ),
            )
        ]
    )
    print(f"  Batch ID: {batch.id} — polling for completion…")

    while True:
        batch = client.messages.batches.retrieve(batch.id)
        if batch.processing_status == "ended":
            break
        counts = batch.request_counts
        print(f"  Status: {batch.processing_status} (processing={counts.processing}, succeeded={counts.succeeded})")
        time.sleep(60)

    # Collect the single result
    response = None
    for result in client.messages.batches.results(batch.id):
        if result.custom_id == "viral-clips":
            if result.result.type != "succeeded":
                print(f"⚠ Batch request did not succeed: type={result.result.type}")
                return []
            response = result.result.message
            break

    if response is None:
        print("⚠ No result found in completed batch.")
        return []

    print(f"  stop_reason={response.stop_reason} output_tokens={response.usage.output_tokens}")

    # Extract the text block from the response
    raw = ""
    for block in response.content:
        if block.type == "text":
            raw = block.text.strip()
            break

    if not raw:
        if response.stop_reason == "max_tokens":
            print("⚠ Claude hit max_tokens before emitting any output (thinking consumed the full budget) — increase max_tokens.")
        else:
            print(f"⚠ Claude returned an empty response (stop_reason={response.stop_reason}).")
        return []

    # Parse JSON — strip accidental markdown fences if present
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    try:
        clips = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"⚠ Could not parse Claude's response as JSON: {e}")
        print("Raw response:", raw[:500])
        return []

    # Validate and sanitise each clip
    valid = []
    for item in clips:
        s = float(item.get("start", 0))
        e = float(item.get("end", 0))
        reason = item.get("reason", "")
        title = item.get("title", "")
        dur = e - s
        if s < 0 or e > total_dur + 5:  # +5s tolerance
            print(f"  Skipping clip {s:.1f}–{e:.1f}s (out of video range)")
            continue
        valid.append({"start": round(s, 2), "end": round(e, 2), "title": title, "reason": reason})

    refined = refine_clip_candidates(valid, transcript)
    distinct = select_distinct_clips(refined, max_count)
    if len(distinct) < len(valid):
        print(f"  Kept {len(distinct)} distinct clip(s) from {len(valid)} candidate(s)")
    from metadata_guard import attach_transcript_excerpts, ground_clip_hooks
    attach_transcript_excerpts(distinct, transcript)
    ground_clip_hooks(distinct)
    kept = []
    for clip in distinct:
        decision = decide_topic_fit(
            " ".join([clip.get("title") or "", clip.get("reason") or "", clip.get("transcript_excerpt") or ""]),
            channel,
        )
        clip["topicFitScore"] = decision["score"]
        clip["topicFitAction"] = decision["action"]
        clip["topicFitHold"] = decision["hold"]
        clip["topicFitReason"] = decision["reason"]
        if decision["action"] == "reassign":
            clip["channel"] = decision["channel"]
            clip["topicFitReassignedFrom"] = decision["assignedChannel"]
            print(f"  Reassigning clip '{clip.get('title')}' from {channel} to {decision['channel']}")
        elif decision["hold"]:
            print(f"  Holding off-topic clip '{clip.get('title')}' for {channel}: {decision['reason']}")
        kept.append(clip)
    kept.sort(key=lambda clip: (-float(clip.get("topicFitScore") or 0), float(clip.get("start") or 0)))
    return kept



def save_clips_json(clips: list[dict], transcript_path: str, suffix: str = ".clips.json") -> str:
    """Save the clip list as a JSON file next to the transcript."""
    out_path = transcript_path.replace(".transcript.json", suffix)
    from json_io import atomic_write_json
    atomic_write_json(out_path, clips)
    return out_path



if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python analyzer.py <transcript.json>")
        print("  Requires ANTHROPIC_API_KEY environment variable.")
        sys.exit(1)

    transcript_file = sys.argv[1]

    if not os.path.exists(transcript_file):
        print(f"Error: file not found: {transcript_file}")
        sys.exit(1)

    if not os.getenv("ANTHROPIC_API_KEY"):
        print("Error: ANTHROPIC_API_KEY is not set.")
        print("  Run:  export ANTHROPIC_API_KEY='sk-ant-...'")
        sys.exit(1)

    clips = find_viral_clips(transcript_file)

    if not clips:
        print("No viral clips found.")
        sys.exit(0)

    out = save_clips_json(clips, transcript_file)

    print(f"\n✓ Found {len(clips)} viral clip(s) → {out}\n")
    for i, c in enumerate(clips, 1):
        print(f"  Clip {i}: {c['start']}s – {c['end']}s ({c['end']-c['start']:.1f}s)")
        print(f"    {c['reason']}")
