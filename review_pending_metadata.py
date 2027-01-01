#!/usr/bin/env python3
"""
Review and correct metadata for pending, unposted clips.

Safe by design:
- never deletes clip files
- never changes channel, schedule slot, or publish status
- never updates already-published YouTube videos
- transcribes one short clip at a time and deletes temp audio
- flags burned-in hooks that cannot be rewritten without re-rendering
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from json_io import atomic_write_json, load_json
from channel_branding import CHANNEL_BRANDING
from metadata_guard import (
    METADATA_GUARD_VERSION,
    check_metadata,
    check_text,
    description_needs_fill,
    ensure_grounded_fields,
    fallback_description,
    grounded_hashtags,
)
from paths import clips_base_dir, data_dir, ffmpeg_bin, schedule_file, thumbnails_dir

PENDING_STATUSES = {"pending"}
CHANNEL_FOLDERS = ("podcast", "minddecoded", "founders", "football", "streamers", "tiktok")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_published(entry: dict) -> bool:
    if not entry:
        return False
    if entry.get("status") in {"done", "uploading"}:
        return True
    if entry.get("videoId") or entry.get("youtubeId"):
        return True
    if entry.get("ytDoneAt"):
        return True
    return False


def is_pending_unposted(entry: dict) -> bool:
    if not entry or is_published(entry):
        return False
    return entry.get("status") in PENDING_STATUSES


def resolve_clip_path(filename: str, entry: dict) -> Path | None:
    filename = Path(filename).name
    base = clips_base_dir()
    channel = (entry or {}).get("channel") or ""
    candidates = []
    if channel:
        candidates.append(base / channel / filename)
    for folder in CHANNEL_FOLDERS:
        candidates.append(base / folder / filename)
    candidates.append(base / filename)
    for path in candidates:
        if path.is_file():
            return path
    return None


def free_bytes(path: Path) -> int:
    usage = os.statvfs(path if path.exists() else path.parent)
    return int(usage.f_bavail * usage.f_frsize)


def transcribe_clip(clip_path: Path) -> str:
    """Transcribe one rendered clip. Temp audio is always deleted."""
    ffmpeg = ffmpeg_bin()
    fd, wav_path = tempfile.mkstemp(prefix="contentos_review_", suffix=".wav")
    os.close(fd)
    try:
        cmd = [
            ffmpeg, "-y", "-i", str(clip_path),
            "-ac", "1", "-ar", "16000", "-vn", wav_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0 or not os.path.isfile(wav_path) or os.path.getsize(wav_path) < 100:
            raise RuntimeError(f"ffmpeg audio extract failed for {clip_path.name}")
        from transcriber import transcribe

        model_size = os.environ.get("METADATA_REVIEW_MODEL", "tiny").strip() or "tiny"
        transcript_path = transcribe(wav_path, model_size=model_size)
        try:
            payload = load_json(transcript_path, {})
        finally:
            for extra in (
                transcript_path,
                str(transcript_path).replace(".transcript.json", ".transcript.partial.json"),
            ):
                try:
                    os.unlink(extra)
                except OSError:
                    pass
        lines = []
        for seg in payload.get("segments") or []:
            text = (seg.get("text") or "").strip()
            if text:
                lines.append(text)
        return " ".join(lines).strip()
    finally:
        try:
            os.unlink(wav_path)
        except OSError:
            pass


def ocr_hook_from_image(image_path: Path) -> str:
    tesseract = os.environ.get("TESSERACT_BIN", "tesseract")
    try:
        result = subprocess.run(
            [tesseract, str(image_path), "stdout", "--psm", "6"],
            capture_output=True, text=True, timeout=20,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    lines = []
    for raw in (result.stdout or "").splitlines():
        line = raw.strip()
        handles = tuple(info["handle"] for info in CHANNEL_BRANDING.values() if info.get("handle"))
        if not line or line.startswith("@Clipperz") or line.startswith(handles):
            continue
        letters = [ch for ch in line if ch.isalpha()]
        if letters and sum(ch.isupper() for ch in letters) / len(letters) >= 0.7:
            lines.append(line)
        if len(lines) >= 3:
            break
    return " ".join(lines).strip()


def recover_hook_title(filename: str, clip_path: Path | None, entry: dict) -> str:
    stored = (entry.get("hookTitle") or entry.get("hook") or "").strip()
    if stored:
        return stored
    thumb = thumbnails_dir() / f"{Path(filename).stem}.jpg"
    if thumb.is_file():
        hook = ocr_hook_from_image(thumb)
        if hook:
            return hook
    if clip_path and clip_path.is_file():
        fd, frame_path = tempfile.mkstemp(prefix="contentos_hook_", suffix=".jpg")
        os.close(fd)
        try:
            subprocess.run(
                [
                    ffmpeg_bin(), "-y", "-ss", "0.6", "-i", str(clip_path),
                    "-frames:v", "1", "-q:v", "3", frame_path,
                ],
                capture_output=True, text=True,
            )
            if os.path.isfile(frame_path) and os.path.getsize(frame_path) > 0:
                return ocr_hook_from_image(Path(frame_path))
        finally:
            try:
                os.unlink(frame_path)
            except OSError:
                pass
    return ""


def rebuild_description(base_text: str, entry: dict, transcript: str) -> str:
    speaker = entry.get("speakerHashtag") or ""
    topical = entry.get("topicalHashtags") or []
    tags = grounded_hashtags(transcript, ([speaker] if speaker else []) + list(topical))
    body = (base_text or fallback_description(transcript)).strip()
    body = body.split("\n\n#")[0].strip()
    if tags:
        return body + "\n\n" + " ".join(tags)
    return body


def review_entry(
    filename: str,
    entry: dict,
    *,
    transcript: str | None = None,
    clip_path: Path | None = None,
    rewrite: bool = True,
) -> dict:
    """Return an updated entry. Channel/status/schedule fields are preserved."""
    updated = dict(entry)
    original_channel = entry.get("channel")
    original_status = entry.get("status")
    original_scheduled = entry.get("scheduledAt")

    excerpt = (transcript or entry.get("transcriptExcerpt") or "").strip()
    hook = recover_hook_title(filename, clip_path, entry)
    fields = {
        "title": entry.get("title") or "",
        "description": entry.get("description") or "",
        "hook": hook,
        "speakerHashtag": entry.get("speakerHashtag") or "",
        "topicalHashtags": entry.get("topicalHashtags") or [],
    }
    issues = check_metadata(fields, excerpt) if excerpt else ["missing transcript"]
    needs_fill = description_needs_fill(entry.get("description") or "")
    if excerpt and needs_fill:
        issues = list(issues) + ["missing written description"]
        fields["description"] = fallback_description(excerpt)
    grounded, _ = ensure_grounded_fields(fields, excerpt, rewrite=rewrite) if excerpt else (
        fields, issues
    )
    if excerpt and description_needs_fill(grounded.get("description") or ""):
        grounded["description"] = fallback_description(excerpt)

    changed = False
    if excerpt and issues:
        new_title = (grounded.get("title") or entry.get("title") or "").strip()
        new_description = rebuild_description(
            grounded.get("description") or entry.get("description") or "",
            {
                "speakerHashtag": grounded.get("speaker_hashtag") or grounded.get("speakerHashtag") or entry.get("speakerHashtag"),
                "topicalHashtags": grounded.get("topical_hashtags") or grounded.get("topicalHashtags") or entry.get("topicalHashtags"),
            },
            excerpt,
        )
        if new_title and new_title != entry.get("title"):
            updated["title"] = new_title
            changed = True
        if new_description and new_description != entry.get("description"):
            updated["description"] = new_description
            changed = True
        speaker = grounded.get("speaker_hashtag") or grounded.get("speakerHashtag")
        if speaker is not None:
            updated["speakerHashtag"] = speaker
        tags = grounded.get("topical_hashtags") or grounded.get("topicalHashtags")
        if tags is not None:
            updated["topicalHashtags"] = grounded_hashtags(excerpt, tags)
        updated["metadataCorrected"] = True
    else:
        updated["metadataCorrected"] = False

    hook_issues = check_text(hook, excerpt, field="hook") if hook and excerpt else []
    hook_needs_review = False
    hook_reason = ""
    if hook_issues:
        hook_needs_review = True
        hook_reason = "; ".join(hook_issues)
    elif not hook and issues:
        hook_needs_review = True
        hook_reason = "burned-in hook could not be verified and original metadata failed transcript checks"
    elif not excerpt:
        hook_needs_review = True
        hook_reason = "clip transcript unavailable; metadata and burned-in hook need review"

    updated["hookTitle"] = hook or updated.get("hookTitle") or ""
    updated["transcriptExcerpt"] = excerpt
    updated["hookNeedsReview"] = hook_needs_review
    if hook_needs_review:
        updated["hookReviewReason"] = hook_reason
    else:
        updated.pop("hookReviewReason", None)
    updated["metadataReviewedAt"] = utc_now()
    updated["metadataGuardVersion"] = METADATA_GUARD_VERSION
    updated["metadataIssues"] = issues

    # Hard safety: never reroute, unschedule, or mark published/deleted.
    updated["channel"] = original_channel
    updated["status"] = original_status
    updated["scheduledAt"] = original_scheduled
    if changed:
        updated["metadataCorrectedAt"] = utc_now()
    return updated


def review_pending_schedule(
    schedule: dict,
    *,
    limit: int | None = None,
    rewrite: bool = True,
    transcribe_missing: bool = True,
    save_path: Path | None = None,
) -> dict:
    reviewed = 0
    corrected = 0
    flagged = 0
    skipped_published = 0
    filenames = list(schedule.keys())
    for filename in filenames:
        entry = schedule.get(filename) or {}
        if is_published(entry) or not is_pending_unposted(entry):
            if is_published(entry):
                skipped_published += 1
            continue
        already_reviewed = (
            entry.get("metadataGuardVersion") == METADATA_GUARD_VERSION
            and entry.get("metadataReviewedAt")
            and not entry.get("metadataReviewRetry")
        )
        if already_reviewed and not description_needs_fill(entry.get("description") or ""):
            continue
        if limit is not None and reviewed >= limit:
            break

        clip_path = resolve_clip_path(filename, entry)
        excerpt = (entry.get("transcriptExcerpt") or "").strip()
        if not excerpt and transcribe_missing and clip_path:
            clip_dir = clip_path.parent
            if free_bytes(clip_dir) < 64 * 1024 * 1024:
                print(f"  Skipping transcription for {filename}: low disk space")
            else:
                try:
                    print(f"  Transcribing pending clip {filename}")
                    excerpt = transcribe_clip(clip_path)
                except Exception as exc:
                    print(f"  Transcript unavailable for {filename}: {exc}")
                    excerpt = ""

        updated = review_entry(
            filename, entry, transcript=excerpt, clip_path=clip_path, rewrite=rewrite,
        )
        schedule[filename] = updated
        if save_path is not None:
            latest = load_json(save_path, {})
            if isinstance(latest, dict) and filename in latest:
                current = latest.get(filename) or {}
                # Preserve live scheduler fields if the clip started uploading mid-review.
                if is_published(current) or current.get("status") != "pending":
                    schedule[filename] = current
                else:
                    merged = dict(current)
                    for key in (
                        "title", "description", "speakerHashtag", "topicalHashtags",
                        "hookTitle", "transcriptExcerpt", "hookNeedsReview", "hookReviewReason",
                        "metadataReviewedAt", "metadataGuardVersion", "metadataIssues",
                        "metadataCorrected", "metadataCorrectedAt",
                    ):
                        if key in updated:
                            merged[key] = updated[key]
                        elif key == "hookReviewReason":
                            merged.pop("hookReviewReason", None)
                    merged["channel"] = current.get("channel")
                    merged["status"] = current.get("status")
                    merged["scheduledAt"] = current.get("scheduledAt")
                    latest[filename] = merged
                    schedule[filename] = merged
                    atomic_write_json(save_path, latest)
        reviewed += 1
        if updated.get("metadataCorrected"):
            corrected += 1
        if updated.get("hookNeedsReview"):
            flagged += 1
        print(
            f"  Reviewed {filename}: corrected={bool(updated.get('metadataCorrected'))} "
            f"hookNeedsReview={bool(updated.get('hookNeedsReview'))}"
        )

    return {
        "reviewed": reviewed,
        "corrected": corrected,
        "flagged": flagged,
        "skippedPublished": skipped_published,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Review at most N pending clips")
    parser.add_argument("--dry-run", action="store_true", help="Print changes without writing schedule.json")
    parser.add_argument("--no-transcribe", action="store_true", help="Do not transcribe clips missing excerpts")
    parser.add_argument("--no-rewrite", action="store_true", help="Use deterministic fallbacks instead of Claude")
    args = parser.parse_args()

    path = schedule_file()
    schedule = load_json(path, {})
    if not isinstance(schedule, dict) or not schedule:
        print(f"No schedule found at {path}")
        return

    working = json.loads(json.dumps(schedule))
    summary = review_pending_schedule(
        working,
        limit=args.limit,
        rewrite=not args.no_rewrite,
        transcribe_missing=not args.no_transcribe,
        save_path=None if args.dry_run else path,
    )
    print(
        f"Pending metadata review: reviewed={summary['reviewed']} "
        f"corrected={summary['corrected']} flagged={summary['flagged']} "
        f"skippedPublished={summary['skippedPublished']}"
    )
    if args.dry_run:
        print("Dry run — schedule.json not written")
        return
    atomic_write_json(path, working)
    report_path = data_dir() / "metadata-review-report.json"
    atomic_write_json(report_path, {"finishedAt": utc_now(), **summary})


if __name__ == "__main__":
    main()
