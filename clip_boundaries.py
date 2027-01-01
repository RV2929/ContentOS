"""Snap clip windows onto complete spoken lines and a 20–60s duration."""

from __future__ import annotations

import re
from typing import Any

CLIPS_MIN_DURATION = 20.0
CLIPS_MAX_DURATION = 60.0
CLIPS_PREFERRED_MAX = 50.0
START_LOOKBACK_S = 2.5
_SENTENCE_END_RE = re.compile(r'[.!?]"?$')
_CONTINUATION_RE = re.compile(
    r"^(and|but|so|because|or|then|that|which|who|whom|whose|if|when|while|"
    r"as|than|to|of|for|with|from|uh|um|like)\b",
    re.I,
)


def extract_words(transcript: dict[str, Any] | None) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for seg in (transcript or {}).get("segments") or []:
        for word in seg.get("words") or []:
            token = str(word.get("word") or "").strip()
            if token and "start" in word and "end" in word:
                words.append({
                    "word": token,
                    "start": float(word["start"]),
                    "end": float(word["end"]),
                })
        if not seg.get("words"):
            text = str(seg.get("text") or "").strip()
            if text and "start" in seg and "end" in seg:
                words.append({
                    "word": text,
                    "start": float(seg["start"]),
                    "end": float(seg["end"]),
                })
    words.sort(key=lambda item: (item["start"], item["end"]))
    return words


def _is_sentence_end(token: str) -> bool:
    return bool(_SENTENCE_END_RE.search((token or "").strip()))


def sentence_start_indexes(words: list[dict[str, Any]]) -> list[int]:
    if not words:
        return []
    starts = [0]
    for idx in range(1, len(words)):
        if _is_sentence_end(words[idx - 1]["word"]):
            starts.append(idx)
    return starts


def _word_index_at(words: list[dict[str, Any]], timestamp: float) -> int:
    for idx, word in enumerate(words):
        if word["end"] > timestamp:
            return idx
    return max(len(words) - 1, 0)


def starts_mid_sentence(words: list[dict[str, Any]], start: float) -> bool:
    if not words:
        return False
    idx = _word_index_at(words, start)
    if idx <= 0:
        return False
    if idx in sentence_start_indexes(words):
        token = words[idx]["word"]
        return bool(_CONTINUATION_RE.search(token))
    return True


def _sentence_start_before(words: list[dict[str, Any]], idx: int) -> int:
    starts = sentence_start_indexes(words)
    previous = 0
    for start_idx in starts:
        if start_idx <= idx:
            previous = start_idx
        else:
            break
    return previous


def _sentence_start_after(words: list[dict[str, Any]], idx: int) -> int | None:
    for start_idx in sentence_start_indexes(words):
        if start_idx > idx:
            return start_idx
    return None


def _sentence_end_before(words: list[dict[str, Any]], timestamp: float, not_before: float) -> float | None:
    candidate = None
    for word in words:
        if word["end"] < not_before:
            continue
        if word["end"] <= timestamp and _is_sentence_end(word["word"]):
            candidate = word["end"]
    return candidate


def snap_clip_window(
    start: float,
    end: float,
    transcript: dict[str, Any] | None,
    *,
    min_duration: float = CLIPS_MIN_DURATION,
    max_duration: float = CLIPS_MAX_DURATION,
    preferred_max: float = CLIPS_PREFERRED_MAX,
) -> tuple[float, float] | None:
    """Return a standalone window, or None if it cannot be made usable."""
    words = extract_words(transcript)
    start = float(start)
    end = float(end)
    if end <= start:
        return None

    if words:
        idx = _word_index_at(words, start)
        if starts_mid_sentence(words, start):
            back_idx = _sentence_start_before(words, idx)
            back_start = words[back_idx]["start"]
            if start - back_start <= START_LOOKBACK_S:
                start = back_start
            else:
                nxt = _sentence_start_after(words, idx)
                if nxt is None:
                    return None
                start = words[nxt]["start"]
        elif idx < len(words):
            start = min(start, words[idx]["start"]) if words[idx]["start"] >= start - 0.15 else start

        if end - start > max_duration:
            trimmed = _sentence_end_before(words, start + max_duration, start + min_duration)
            end = trimmed if trimmed is not None else start + max_duration
        elif end - start > preferred_max:
            trimmed = _sentence_end_before(words, start + preferred_max, start + min_duration)
            if trimmed is not None:
                end = trimmed

        if end - start < min_duration:
            target = min(start + min_duration, words[-1]["end"])
            extended = None
            for word in words:
                if word["end"] >= target and _is_sentence_end(word["word"]):
                    extended = word["end"]
                    break
            if extended is not None and extended - start <= max_duration:
                end = extended
            elif words[-1]["end"] - start >= min_duration:
                end = min(words[-1]["end"], start + max_duration)

    duration = end - start
    if duration > max_duration:
        end = start + max_duration
        duration = max_duration
    if duration < min_duration or duration > max_duration:
        return None
    if words and starts_mid_sentence(words, start):
        return None
    return round(start, 2), round(end, 2)


def refine_clip_candidates(
    clips: list[dict[str, Any]],
    transcript: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    refined: list[dict[str, Any]] = []
    for clip in clips:
        window = snap_clip_window(float(clip.get("start", 0.0)), float(clip.get("end", 0.0)), transcript)
        if not window:
            print(
                f"  Skipping clip {clip.get('start')}–{clip.get('end')}s "
                "(needs a complete opening line and a 20–60s standalone window)"
            )
            continue
        updated = dict(clip)
        updated["start"], updated["end"] = window
        refined.append(updated)
    return refined
