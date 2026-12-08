"""Keep each Telegram post's copy within one 280-character message."""
from __future__ import annotations

import re

LIMIT = 280
_URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_TAG = re.compile(r"(?<![\w/])#[\w]+", re.UNICODE)


def character_count(text: str) -> int:
    """Count UTF-16 units so emoji cannot break the conservative cap."""
    return len(text.encode("utf-16-le")) // 2


def fit_copy(text: str) -> str:
    if character_count(text) <= LIMIT:
        return text

    # Reserve room for the existing X link and source hashtags. Keep these
    # intact rather than emitting a broken link or split hashtag.
    urls = [m.group().rstrip(".,;:!?)]") for m in _URL.finditer(text)]
    link = next((url for url in urls if re.match(r"https?://(?:www\.)?(?:x|twitter)\.com/", url, re.I)),
                urls[0] if urls else "")
    if character_count(link) > 80:
        link = ""
    without_urls = _URL.sub("", text)
    tags = list(dict.fromkeys(t for t in _TAG.findall(without_urls) if character_count(t) <= 40))
    suffix = "\n".join(filter(None, (link, " ".join(tags[:3]))))
    separator = "\n\n" if suffix else ""
    budget = LIMIT - character_count(separator + suffix)
    body_lines = []
    for original in text.splitlines():
        if (_URL.search(original)
                and re.match(r"\s*(?:follow|source|read more|full report)\b", original, re.I)):
            continue
        line = _TAG.sub("", _URL.sub("", original))
        line = " ".join(line.split()).rstrip(" ,;:-")
        if line:
            body_lines.append(line)
    body = "\n".join(body_lines)
    if character_count(body) <= budget:
        return body + separator + suffix if body else suffix
    # Choose the last complete sentence that fits, unless it would discard
    # most of the available space (e.g. a short heading ending in a period).
    end = 0
    for match in re.finditer(r"[.!?](?=\s|$)", body):
        if character_count(body[:match.end()]) > budget:
            break
        end = match.end()
    if end >= budget // 2:
        return body[:end] + separator + suffix

    lead = []
    used = 0
    for word in body.split():
        size = character_count(word) + bool(lead)
        if used + size + 1 > budget:
            break
        lead.append(word)
        used += size
    clipped = " ".join(lead).rstrip(" ,;:-") + "…" if lead else "…"
    return clipped + separator + suffix
