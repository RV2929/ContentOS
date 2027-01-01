#!/usr/bin/env python3
"""
Score pending clips for channel fit, hold clear off-topic clips, and reassign
clips that clearly belong on another ContentOS channel.

Safe by design:
- never deletes clip files
- never re-renders the backlog
- never edits published YouTube videos
- never changes publish status
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from json_io import atomic_write_json, load_json
from paths import clips_base_dir, data_dir, schedule_file
from review_pending_metadata import is_pending_unposted, is_published, resolve_clip_path
from topic_fit import TOPIC_FIT_VERSION, apply_topic_fit


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def maybe_move_clip(filename: str, entry: dict, destination: str) -> None:
    source = resolve_clip_path(filename, entry)
    if not source:
        return
    target_dir = clips_base_dir() / destination
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / Path(filename).name
    if source.resolve() == target.resolve():
        return
    if target.exists():
        return
    try:
        shutil.move(str(source), str(target))
    except OSError as exc:
        print(f"  Warning: could not move {filename} to {destination}: {exc}")


def review_pending_topic_fit(
    schedule: dict,
    *,
    limit: int | None = None,
    save_path: Path | None = None,
    move_files: bool = True,
) -> dict:
    reviewed = 0
    held = 0
    reassigned = 0
    skipped_published = 0
    for filename, entry in list(schedule.items()):
        entry = entry or {}
        if is_published(entry) or not is_pending_unposted(entry):
            if is_published(entry):
                skipped_published += 1
            continue
        if entry.get("topicFitVersion") == TOPIC_FIT_VERSION and entry.get("topicFitReviewedAt"):
            continue
        if limit is not None and reviewed >= limit:
            break

        original_status = entry.get("status")
        original_scheduled = entry.get("scheduledAt")
        payload = dict(entry)
        payload["filename"] = filename
        updated = apply_topic_fit(payload, entry.get("channel"))
        updated["status"] = original_status
        updated["scheduledAt"] = original_scheduled
        updated["topicFitReviewedAt"] = utc_now()
        if updated.get("topicFitHold"):
            held += 1
        if updated.get("channel") != entry.get("channel"):
            reassigned += 1
            if move_files:
                maybe_move_clip(filename, entry, updated["channel"])
        schedule[filename] = updated
        if save_path is not None:
            latest = load_json(save_path, {})
            if isinstance(latest, dict) and filename in latest:
                current = latest.get(filename) or {}
                if is_published(current) or current.get("status") != "pending":
                    schedule[filename] = current
                else:
                    merged = dict(current)
                    for key in (
                        "channel", "topicFitScore", "topicFitHold", "topicFitReason",
                        "topicFitAction", "topicFitScores", "topicFitVersion",
                        "topicFitReviewedAt", "topicFitReassignedFrom",
                    ):
                        if key in updated:
                            merged[key] = updated[key]
                        elif key == "topicFitReassignedFrom":
                            merged.pop("topicFitReassignedFrom", None)
                    merged["status"] = current.get("status")
                    merged["scheduledAt"] = current.get("scheduledAt")
                    latest[filename] = merged
                    schedule[filename] = merged
                    atomic_write_json(save_path, latest)
        reviewed += 1
        print(
            f"  Topic fit {filename}: action={updated.get('topicFitAction')} "
            f"channel={updated.get('channel')} hold={bool(updated.get('topicFitHold'))} "
            f"score={updated.get('topicFitScore')}"
        )

    return {
        "reviewed": reviewed,
        "held": held,
        "reassigned": reassigned,
        "skippedPublished": skipped_published,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Review at most N pending clips")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-move", action="store_true", help="Do not move clip files between channel folders")
    args = parser.parse_args()

    path = schedule_file()
    schedule = load_json(path, {})
    if not isinstance(schedule, dict) or not schedule:
        print(f"No schedule found at {path}")
        return

    working = json.loads(json.dumps(schedule))
    summary = review_pending_topic_fit(
        working,
        limit=args.limit,
        save_path=None if args.dry_run else path,
        move_files=not args.no_move,
    )
    print(
        f"Pending topic-fit review: reviewed={summary['reviewed']} held={summary['held']} "
        f"reassigned={summary['reassigned']} skippedPublished={summary['skippedPublished']}"
    )
    if args.dry_run:
        print("Dry run — schedule.json not written")
        return
    atomic_write_json(path, working)
    atomic_write_json(data_dir() / "topic-fit-review-report.json", {"finishedAt": utc_now(), **summary})


if __name__ == "__main__":
    main()
