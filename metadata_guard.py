"""
Keep clip titles, on-screen hooks, descriptions, and hashtags faithful to the
clip transcript.

Jokes, hypotheticals, and quotes must not be rewritten as news that a real
person died, or as unattributed claims that a real person did something the
transcript does not support. Statements stay attached to the speakers and
topics that actually appear in the clip.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

METADATA_GUARD_VERSION = 1

ACCURACY_RULES = """
Accuracy rules (mandatory):
- Every title, hook, description, and hashtag must be grounded in THIS clip's transcript.
- Stay engaging, but do not invent events, motives, or outcomes that were not said.
- Jokes, hypotheticals, rhetorical questions, and quoted lines must stay framed as jokes, hypotheticals, or quotes. They must not become claims that a real person died, or statements that a real person did something.
- Only attribute a statement or topic to a speaker when the transcript supports that attribution. If the speaker is unnamed, say "a speaker" / "the hosts" rather than guessing.
- If someone quotes another person, keep it a quote. Do not convert the quote into a fact asserted by the channel.
- Source-video titles and outside news are not evidence for what this clip says.
- Do not use a person's death as a hook unless this clip's transcript itself reports that death as news (for example "X passed away" / "X died"). Lines like "everybody dies", funeral jokes, or "when we die" are not a death announcement.
""".strip()

_STOPWORDS = {
    "the", "a", "an", "of", "to", "and", "or", "in", "on", "for", "with", "at",
    "from", "by", "is", "are", "was", "were", "be", "this", "that", "it", "as",
    "his", "her", "their", "its", "our", "your", "my", "you", "they", "we",
    "he", "she", "i", "me", "him", "them", "but", "if", "so", "than", "then",
    "when", "what", "who", "how", "why", "not", "no", "yes", "just", "about",
}

_GENERIC_NAME_WORDS = {
    "shorts", "viral", "founders", "podcast", "clip", "legacy", "humor",
    "dark", "humor", "hook", "title", "watch", "full", "series",
    "okay", "act", "everybody", "everyone", "genuinely", "peak", "when",
    "then", "that", "this", "here", "there", "well", "yeah",
}

_DEATH_CLAIM_RE = re.compile(
    r"\b("
    r"dies|died|dying|death of|dead at|passed away|passes away|"
    r"obituar(?:y|ies)|rip\b|rest in peace|final tribute|"
    r"has died|have died"
    r")\b",
    re.I,
)

_DEATH_NEWS_RE = re.compile(
    r"\b("
    r"passed away|passes away|has died|have died|died (?:on|at|peacefully)|"
    r"dies at|death of|obituar(?:y|ies)|rest in peace|\brip\b"
    r")\b",
    re.I,
)

_GENERIC_DEATH_TALK_RE = re.compile(
    r"\b("
    r"everybody eventually dies|everyone dies|we're all going to|"
    r"when we die|when you die|if i die|open funeral|funeral call|"
    r"funeral attendance"
    r")\b",
    re.I,
)

_SERIOUS_CLAIM_RE = re.compile(
    r"("
    r"failed (?:his|her|their) (?:own )?(?:children|kids|family)|"
    r"failure (?:as a father|to (?:his|her|their) (?:own )?(?:children|kids|family))|"
    r"father'?s failure|failed as a father|"
    r"hoard(?:s|ing|ed)? (?:vast )?wealth|"
    r"shortchang(?:e|ed|ing) (?:his|her|their) grand|"
    r"hoarding wealth from (?:his|her) grandkids"
    r")",
    re.I,
)

_ATTRIBUTION_RE = re.compile(
    r"\b("
    r"says|said|jokes|joked|asks|asked|quotes|quoted|according to|"
    r"a speaker|the hosts?|a host|a producer|hypothetical|"
    r"on the podcast"
    r")\b",
    re.I,
)

_NON_PERSON_NAME_TOKENS = {
    "press", "game", "move", "choice", "failure", "legacy", "humor", "dark",
    "final", "tribute", "tributes", "peak", "boomer", "father",
}

_HYPOTHETICAL_RE = re.compile(
    r"\b(if i|i would|the idea that i|how i would|what i would)\b",
    re.I,
)

_NAME_STOPWORDS = {
    "dies", "died", "dying", "death", "dead", "rip", "legacy", "humor",
    "meets", "dark", "final", "tribute", "tributes",
}
_NAME_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+|[A-Z][a-z]{2,})\b")
_HASHTAG_RE = re.compile(r"#\w+")


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def strip_hashtags(text: str) -> str:
    return _HASHTAG_RE.sub(" ", text or "").strip()


_FOLLOW_LINE_RE = re.compile(r"Follow @[A-Za-z0-9_]+ for daily clips", re.I)


def written_description_body(description: str) -> str:
    text = _FOLLOW_LINE_RE.sub(" ", description or "")
    text = strip_hashtags(text)
    return re.sub(r"\s+", " ", text).strip()


def description_needs_fill(description: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", written_description_body(description))
    return len(letters) < 24


def _split_camel(text: str) -> str:
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")


def extract_names(text: str) -> list[str]:
    names = []
    for match in _NAME_RE.findall(_split_camel(text or "")):
        cleaned = match.strip()
        if cleaned.lower() in _STOPWORDS or cleaned.lower() in _GENERIC_NAME_WORDS:
            continue
        parts = [p for p in cleaned.split() if p.lower() not in _NAME_STOPWORDS]
        cleaned = " ".join(parts).strip()
        if not cleaned or cleaned.lower() in _STOPWORDS:
            continue
        if cleaned not in names:
            names.append(cleaned)
    return names


def _name_in_transcript(name: str, transcript: str) -> bool:
    haystack = normalize_text(transcript)
    needle = normalize_text(name)
    if not needle:
        return True
    if needle in haystack:
        return True
    parts = [p for p in needle.split() if p not in _STOPWORDS]
    if parts and parts[-1] in haystack:
        return True
    return bool(parts) and all(part in haystack for part in parts)


def transcript_reports_death(transcript: str, person: str | None = None) -> bool:
    """True only when the clip itself reports a death as news."""
    text = transcript or ""
    if not _DEATH_NEWS_RE.search(text):
        return False
    if person and not _name_in_transcript(person, text):
        # Allow "he passed away" only when the person is named nearby in the clip.
        return False
    # Generic mortality talk is not a news report, even if "dies" appears.
    news_bits = [m.group(0) for m in _DEATH_NEWS_RE.finditer(text)]
    if not news_bits:
        return False
    if person:
        window_ok = False
        lowered = text.lower()
        person_l = person.lower()
        for bit in news_bits:
            idx = lowered.find(bit.lower())
            if idx < 0:
                continue
            window = lowered[max(0, idx - 80): idx + len(bit) + 80]
            if person_l in window or any(part in window for part in person_l.split() if len(part) > 2):
                window_ok = True
                break
        return window_ok
    return True


def death_claim_issues(text: str, transcript: str) -> list[str]:
    issues = []
    body = strip_hashtags(text)
    newsy = bool(
        re.search(r"\bdies at \d+", body, re.I)
        or re.search(r"\b(passed away|final tribute|obituar(?:y|ies)|rest in peace|\brip\b)\b", body, re.I)
        or re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\s+(dies|died)\b", body)
    )
    generic_death = bool(_DEATH_CLAIM_RE.search(body) or _GENERIC_DEATH_TALK_RE.search(body))
    if not newsy and not generic_death:
        return issues

    names = extract_names(body)
    if newsy:
        if names:
            for name in names:
                if not transcript_reports_death(transcript, name):
                    issues.append(
                        f"death claim about {name} is not reported as news in the clip transcript"
                    )
            return issues
        if not transcript_reports_death(transcript):
            issues.append("death claim is not reported as news in the clip transcript")
        return issues

    # Generic mortality talk is allowed when the clip itself says those words.
    if generic_death and normalize_text(body) and any(
        token in normalize_text(transcript) for token in ("dies", "die", "funeral", "death")
    ):
        return issues
    if not transcript_reports_death(transcript):
        issues.append("death claim is not reported as news in the clip transcript")
    return issues


def serious_claim_issues(text: str, transcript: str) -> list[str]:
    issues = []
    body = strip_hashtags(text)
    if not _SERIOUS_CLAIM_RE.search(body):
        return issues
    transcript_n = normalize_text(transcript)
    attributed = bool(_ATTRIBUTION_RE.search(body))
    hypothetical_source = bool(_HYPOTHETICAL_RE.search(transcript or ""))
    if hypothetical_source and not attributed:
        issues.append(
            "hypothetical or first-person remark was rewritten as a factual claim about a real person"
        )
    elif not attributed:
        # Quoted jokes still need attribution so the channel is not asserting them.
        if _SERIOUS_CLAIM_RE.search(transcript or "") or "boomer" in transcript_n:
            issues.append(
                "serious claim from the clip must be attributed to the speaker or framed as a quote/joke"
            )
        else:
            issues.append("serious claim about a real person is not supported by the transcript")
    return issues


def unsupported_name_issues(text: str, transcript: str) -> list[str]:
    issues = []
    if not (transcript or "").strip():
        return issues
    alias_map = {
        "oracle of omaha": "buffett",
        "the oracle": "buffett",
    }
    for name in extract_names(strip_hashtags(text)):
        # Single capitalized words are too noisy in titles ("Peak", "Choice").
        # Person-level checks focus on multi-word names and known aliases.
        if " " not in name and name.lower() not in alias_map:
            continue
        tokens = [t.lower() for t in name.split()]
        if any(token in _NON_PERSON_NAME_TOKENS for token in tokens):
            continue
        if _name_in_transcript(name, transcript):
            continue
        alias = alias_map.get(name.lower())
        if alias and alias in normalize_text(transcript):
            continue
        issues.append(f"name '{name}' is not supported by the clip transcript")
    return issues


def check_text(text: str, transcript: str, *, field: str = "text") -> list[str]:
    issues = []
    issues.extend(death_claim_issues(text, transcript))
    issues.extend(serious_claim_issues(text, transcript))
    if field != "hashtag":
        issues.extend(unsupported_name_issues(text, transcript))
    return [f"{field}: {issue}" for issue in issues]


def check_metadata(fields: dict[str, Any], transcript: str) -> list[str]:
    issues: list[str] = []
    for key in ("title", "description", "hook", "hookTitle", "speaker_hashtag", "speakerHashtag"):
        value = fields.get(key)
        if value:
            issues.extend(check_text(str(value), transcript, field=key))
    tags = fields.get("topical_hashtags") or fields.get("topicalHashtags") or []
    if isinstance(tags, str):
        tags = tags.split()
    for tag in tags:
        issues.extend(check_text(str(tag).replace("#", " "), transcript, field="hashtag"))
    description = fields.get("description") or ""
    for tag in _HASHTAG_RE.findall(description):
        issues.extend(check_text(tag.replace("#", " "), transcript, field="hashtag"))
    # De-dupe while keeping order.
    seen = set()
    unique = []
    for issue in issues:
        if issue not in seen:
            seen.add(issue)
            unique.append(issue)
    return unique


def _content_words(transcript: str, limit: int = 8) -> list[str]:
    words = re.findall(r"[A-Za-z0-9']+", transcript or "")
    kept = []
    for word in words:
        if word.lower() in _STOPWORDS:
            continue
        kept.append(word)
        if len(kept) >= limit:
            break
    return kept


def _safe_content_words(transcript: str, limit: int = 8) -> list[str]:
    words = _content_words(transcript, limit=limit + 6)
    if transcript_reports_death(transcript):
        return words[:limit]
    blocked = {"dies", "died", "dying", "death", "dead", "funeral"}
    kept = [w for w in words if w.lower() not in blocked]
    return kept[:limit]


def _sentences(transcript: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", (transcript or "").strip()))
    return [part.strip(" \"'") for part in parts if part.strip(" \"'")]


def _best_sentence(transcript: str) -> str:
    sentences = _sentences(transcript)
    if not sentences:
        return ""
    scored = []
    for sentence in sentences:
        generic_death = bool(_GENERIC_DEATH_TALK_RE.search(sentence) or re.search(r"\bdies\b", sentence, re.I))
        if generic_death and not transcript_reports_death(transcript) and len(sentences) > 1:
            continue
        words = re.findall(r"[A-Za-z0-9']+", sentence)
        score = min(len(words), 18)
        if extract_names(sentence):
            score += 6
        if '"' in sentence or "said" in sentence.lower() or "joke" in sentence.lower():
            score += 3
        if _HYPOTHETICAL_RE.search(sentence) or _SERIOUS_CLAIM_RE.search(sentence):
            score += 4
        scored.append((score, sentence))
    if not scored:
        return sentences[0]
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def fallback_hook(transcript: str) -> str:
    sentence = _best_sentence(transcript)
    words = re.findall(r"[A-Za-z0-9']+", sentence)
    if not words:
        words = _safe_content_words(transcript, 6)
    if not words:
        return "CLIP HIGHLIGHT"
    hook = " ".join(words[:5]).upper()
    if (_HYPOTHETICAL_RE.search(transcript or "") or _SERIOUS_CLAIM_RE.search(sentence)) and "SAID" not in hook:
        hook = ("SPEAKER SAYS " + hook)[:60]
    if check_text(hook, transcript, field="hook"):
        words = _safe_content_words(transcript, 6)
        hook = " ".join(words[:5]).upper() if words else "CLIP HIGHLIGHT"
    return hook[:60]


def fallback_title(transcript: str) -> str:
    sentence = _best_sentence(transcript)
    if not sentence:
        return "Clip highlight from the conversation"
    title = sentence[0].upper() + sentence[1:]
    if (_HYPOTHETICAL_RE.search(transcript or "") or _SERIOUS_CLAIM_RE.search(sentence)) and not _ATTRIBUTION_RE.search(title):
        title = f"A speaker says: {title}"
    if len(title) > 90:
        title = title[:87].rsplit(" ", 1)[0] + "..."
    if check_text(title, transcript, field="title"):
        words = _safe_content_words(transcript, 10)
        title = " ".join(words[:8]) if words else "Clip highlight from the conversation"
        title = title[0].upper() + title[1:]
    return title[:90]


def fallback_description(transcript: str) -> str:
    sentence = _best_sentence(transcript)
    excerpt = sentence or re.sub(r"\s+", " ", (transcript or "").strip())
    if not excerpt:
        return "A short clip from the conversation, using only what is said on camera."
    snippet = excerpt[:180].rstrip(" ,.;:")
    return f"🎙️ A speaker in the clip says: {snippet}."


def grounded_hashtags(transcript: str, existing: list[str] | None = None) -> list[str]:
    tags = []
    for tag in existing or []:
        token = "#" + re.sub(r"[^A-Za-z0-9]", "", str(tag))
        if token == "#":
            continue
        if check_text(token.replace("#", " "), transcript, field="hashtag"):
            continue
        if token not in tags:
            tags.append(token)
    for name in extract_names(transcript):
        token = "#" + re.sub(r"[^A-Za-z0-9]", "", name)
        if len(token) > 2 and token not in tags:
            tags.append(token)
        if len(tags) >= 8:
            break
    return tags[:10]


def apply_fallback_metadata(transcript: str, current: dict[str, Any] | None = None) -> dict[str, Any]:
    current = current or {}
    title = fallback_title(transcript)
    description = fallback_description(transcript)
    hook = fallback_hook(transcript)
    tags = grounded_hashtags(transcript, current.get("topical_hashtags") or current.get("topicalHashtags") or [])
    speaker = ""
    names = extract_names(transcript)
    if names:
        speaker = "#" + re.sub(r"[^A-Za-z0-9]", "", names[0]).lower()
    return {
        "title": title,
        "description": description,
        "hook": hook,
        "speaker_hashtag": speaker,
        "topical_hashtags": tags,
    }


def ensure_grounded_fields(
    fields: dict[str, Any],
    transcript: str,
    *,
    rewrite: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """Return metadata that passes transcript checks, plus any original issues."""
    issues = check_metadata(fields, transcript)
    grounded = dict(fields)
    if not issues:
        return grounded, []

    if rewrite:
        rewritten = rewrite_metadata_with_claude(fields, transcript)
        if rewritten:
            rewritten_issues = check_metadata(rewritten, transcript)
            if not rewritten_issues:
                return rewritten, issues
            grounded = rewritten

    fallback = apply_fallback_metadata(transcript, grounded)
    # Keep engaging copy when a single field is still usable.
    for key in ("title", "description", "hook"):
        candidate = grounded.get(key) or fields.get(key) or ""
        if candidate and not check_text(str(candidate), transcript, field=key):
            fallback[key] = candidate
    fallback_issues = check_metadata(fallback, transcript)
    if fallback_issues:
        # Last resort: strip to transcript-only fallback, which is constructed to pass.
        fallback = apply_fallback_metadata(transcript, {})
    return fallback, issues


def rewrite_metadata_with_claude(fields: dict[str, Any], transcript: str) -> dict[str, Any] | None:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic
    except Exception:
        return None

    prompt = f"""You rewrite short-form clip metadata so it stays punchy and accurate.

{ACCURACY_RULES}

Clip transcript:
---
{transcript}
---

Current metadata:
{json.dumps({k: fields.get(k) for k in ("title", "description", "hook", "speaker_hashtag", "topical_hashtags")}, ensure_ascii=False)}

Return ONLY valid JSON:
{{"title":"...","description":"...","hook":"...","speaker_hashtag":"...","topical_hashtags":["#..."]}}

Requirements:
- title: engaging YouTube Shorts title, 40-100 chars, 1-2 emojis max
- hook: ALL CAPS on-screen hook, 5 words max, optional trailing emoji
- description: 2 sentences, opens with 1 emoji, no hashtags
- speaker_hashtag: lowercase hashtag only if that person is named in the transcript, else ""
- topical_hashtags: 4-8 hashtags grounded in the transcript
"""
    try:
        client = anthropic.Anthropic()
        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = ""
        for block in response.content:
            if getattr(block, "type", "") == "text":
                raw = block.text.strip()
                break
        raw = re.sub(r"```(?:json)?|```", "", raw).strip()
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        return {
            "title": (data.get("title") or "").strip(),
            "description": (data.get("description") or "").strip(),
            "hook": (data.get("hook") or "").strip(),
            "speaker_hashtag": (data.get("speaker_hashtag") or "").strip(),
            "topical_hashtags": data.get("topical_hashtags") or [],
        }
    except Exception as exc:
        print(f"  Warning: grounded metadata rewrite failed ({exc})")
        return None


def attach_transcript_excerpts(clips: list[dict], transcript: dict) -> list[dict]:
    from analyzer import _excerpt_for_range

    for clip in clips:
        start = float(clip.get("start", 0.0))
        end = float(clip.get("end", 0.0))
        clip["transcript_excerpt"] = _excerpt_for_range(transcript, start, end)
    return clips


def ground_clip_hooks(clips: list[dict]) -> list[dict]:
    """Rewrite analyzer hooks that are not faithful to each clip transcript."""
    for clip in clips:
        excerpt = clip.get("transcript_excerpt") or ""
        hook = clip.get("title") or ""
        fields = {"hook": hook, "title": hook}
        grounded, issues = ensure_grounded_fields(fields, excerpt, rewrite=True)
        if issues:
            new_hook = grounded.get("hook") or fallback_hook(excerpt)
            print(f"  Grounded hook '{hook}' → '{new_hook}' ({'; '.join(issues[:2])})")
            clip["title"] = new_hook
            clip["hook_grounded"] = True
        clip["hookTitle"] = clip.get("title") or ""
    return clips
