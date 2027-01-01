"""Score clips and source videos against each ContentOS YouTube channel."""

from __future__ import annotations

import re
from typing import Any

from scheduler_queue import normalize_channel

YOUTUBE_CHANNELS = ("podcast", "minddecoded", "founders")
TOPIC_FIT_VERSION = 1
HOLD_SCORE = 2.0
REASSIGN_MIN_SCORE = 4.0
REASSIGN_MARGIN = 3.0

CHANNEL_TOPICS = {
    "podcast": {
        "positive": (
            "ufc", "mma", "boxing", "boxer", "fighter", "fighters", "fight night",
            "knockout", "octagon", "title fight", "weigh in", "weigh-in", "combat sports",
            "kickboxing", "muay thai", "wrestler", "wrestling", "athlete", "athletes",
            "discipline", "rivalry", "beef", "callout", "call out", "trash talk", "feud",
            "dana white", "makhachev", "adesanya", "pereira", "topuria", "mcgregor",
        ),
        "negative": (
            "football", "soccer", "premier league", "nfl", "quarterback", "touchdown",
            "taylor sheridan", "yellowstone", "navy seal", "seal team", "startup",
            "parenting", "narcissist",
        ),
        "stale": (
            "shamrock", "tito ortiz", "old school", "old-school", "nostalgia",
            "back in the day", "back in my day",
        ),
    },
    "minddecoded": {
        "positive": (
            "psychology", "psychologist", "relationship", "relationships", "manipulation",
            "manipulate", "manipulative", "parenting", "parent", "parents", "mindset",
            "narcissist", "gaslight", "gaslighting", "attachment", "trauma", "dating",
            "marriage", "anxiety", "therapy", "therapist", "emotion", "emotional",
            "toxic", "boundaries", "children", "childhood", "kids",
        ),
        "negative": (
            "ufc", "mma", "knockout", "octagon", "taylor sheridan", "navy seal",
            "startup valuation",
        ),
        "stale": (),
    },
    "founders": {
        "positive": (
            "founder", "founders", "startup", "entrepreneur", "business", "money",
            "artificial intelligence", "openai", "billionaire", "investor", "investing",
            "revenue", "company", "ceo", "wealth", "profit", "valuation", "venture",
            "ai model", "ai company", "machine learning",
        ),
        "negative": (
            "taylor sheridan", "yellowstone", "navy seal", "seal team", "ufc", "mma",
            "knockout", "octagon", "premier league", "parenting tips",
        ),
        "stale": (),
    },
}

_AI_WORD_RE = re.compile(r"\bai\b", re.I)


def _normalize_channel(channel: str | None) -> str:
    key = normalize_channel(channel)
    return key if key in YOUTUBE_CHANNELS else "podcast"


def clip_text(payload: dict[str, Any] | None) -> str:
    payload = payload or {}
    parts = [
        payload.get("title") or "",
        payload.get("hookTitle") or payload.get("hook") or "",
        payload.get("reason") or "",
        payload.get("transcriptExcerpt") or payload.get("transcript_excerpt") or "",
        payload.get("description") or "",
        payload.get("filename") or "",
        payload.get("batchId") or "",
        payload.get("sourceTitle") or "",
    ]
    tags = payload.get("topicalHashtags") or payload.get("topical_hashtags") or []
    if isinstance(tags, list):
        parts.append(" ".join(str(tag) for tag in tags))
    speaker = payload.get("speakerHashtag") or payload.get("speaker_hashtag") or ""
    if speaker:
        parts.append(str(speaker).replace("#", " "))
    return " ".join(part for part in parts if part)


def _count_hits(text: str, phrases: tuple[str, ...]) -> int:
    haystack = f" {re.sub(r'[^a-z0-9]+', ' ', (text or '').lower())} "
    hits = 0
    for phrase in phrases:
        needle = f" {re.sub(r'[^a-z0-9]+', ' ', phrase.lower()).strip()} "
        if needle.strip() and needle in haystack:
            hits += 1
    return hits


def score_channel(text: str, channel: str) -> dict[str, Any]:
    key = _normalize_channel(channel)
    topics = CHANNEL_TOPICS[key]
    positive = _count_hits(text, topics["positive"])
    negative = _count_hits(text, topics["negative"])
    stale = _count_hits(text, topics["stale"])
    if key == "founders" and _AI_WORD_RE.search(text or ""):
        positive += 1
    score = (positive * 2.0) - (negative * 3.0) - (stale * 1.5)
    return {
        "channel": key,
        "score": score,
        "positive": positive,
        "negative": negative,
        "stale": stale,
    }


def score_all_channels(text: str) -> dict[str, dict[str, Any]]:
    return {channel: score_channel(text, channel) for channel in YOUTUBE_CHANNELS}


def decide_topic_fit(text: str, assigned_channel: str | None) -> dict[str, Any]:
    assigned = _normalize_channel(assigned_channel)
    scores = score_all_channels(text)
    assigned_score = float(scores[assigned]["score"])
    ranked = sorted(
        YOUTUBE_CHANNELS,
        key=lambda channel: (scores[channel]["score"], channel == assigned),
        reverse=True,
    )
    best = ranked[0]
    best_score = float(scores[best]["score"])
    action = "keep"
    hold = False
    reason = "on-topic or not clearly off-topic"
    destination = assigned

    if (
        best != assigned
        and best_score >= REASSIGN_MIN_SCORE
        and best_score >= assigned_score + REASSIGN_MARGIN
    ):
        action = "reassign"
        destination = best
        reason = f"fits {best} better than {assigned}"
    elif assigned_score < HOLD_SCORE and scores[assigned]["negative"] >= 1:
        action = "hold"
        hold = True
        reason = f"clearly off-topic for {assigned}"

    # Stale combat nostalgia stays postable, but ranks below current drama.
    posting_score = assigned_score if action != "reassign" else best_score
    if action == "keep" and scores[assigned]["stale"]:
        posting_score -= 1.5 * scores[assigned]["stale"]

    return {
        "assignedChannel": assigned,
        "channel": destination,
        "action": action,
        "hold": hold,
        "reason": reason,
        "score": posting_score,
        "assignedScore": assigned_score,
        "bestChannel": best,
        "bestScore": best_score,
        "scores": {channel: scores[channel]["score"] for channel in YOUTUBE_CHANNELS},
        "version": TOPIC_FIT_VERSION,
    }


def apply_topic_fit(entry: dict[str, Any], assigned_channel: str | None = None) -> dict[str, Any]:
    updated = dict(entry)
    assigned = assigned_channel or entry.get("channel") or "podcast"
    decision = decide_topic_fit(clip_text(entry), assigned)
    updated["topicFitScore"] = decision["score"]
    updated["topicFitHold"] = bool(decision["hold"])
    updated["topicFitReason"] = decision["reason"]
    updated["topicFitAction"] = decision["action"]
    updated["topicFitScores"] = decision["scores"]
    updated["topicFitVersion"] = TOPIC_FIT_VERSION
    if decision["action"] == "reassign":
        updated["topicFitReassignedFrom"] = decision["assignedChannel"]
        updated["channel"] = decision["channel"]
        updated["topicFitHold"] = False
    elif decision["action"] == "hold":
        updated["topicFitHold"] = True
    else:
        updated["topicFitHold"] = False
        updated.pop("topicFitReassignedFrom", None)
    return updated


def source_channel_decision(text: str, requested_channel: str | None) -> dict[str, Any]:
    """Pick a destination channel for a queued podcast or source video."""
    return decide_topic_fit(text, requested_channel)
