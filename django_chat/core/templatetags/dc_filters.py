from __future__ import annotations

import re
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

from django import template
from django.templatetags.static import static

register = template.Library()


_PLATFORM_ICON_SLUGS = {
    "apple podcasts": "apple-podcasts",
    "overcast": "overcast",
    "pocketcast": "pocket-casts",
    "pocket casts": "pocket-casts",
    "youtube": "youtube",
    "spotify": "spotify",
    "amazon music and audible": "amazon-music",
    "amazon music": "amazon-music",
    "audible": "audible",
}


_COMBINED_AMAZON_AUDIBLE_NAME = "Amazon Music and Audible"
_AMAZON_MUSIC_DISPLAY_NAME = "Amazon Music"
_AUDIBLE_DISPLAY_NAME = "Audible"
_AUDIBLE_URL = (
    "https://www.audible.de/podcast/Django-Chat/B08JKRSG27"
    "?source_code=ASSGB149080119000H&share_location=pdp"
)


@register.filter
def duration_minutes(duration: int | timedelta | None) -> str:
    """Render a duration (seconds or timedelta) as a `'N MIN'` label, or empty string."""
    if not duration:
        return ""
    seconds = duration.total_seconds() if isinstance(duration, timedelta) else duration
    minutes = round(int(seconds) / 60)
    return f"{minutes} MIN"


# Plain non-negative digits only (no signs, exponents, nan/inf), bounded so the
# Decimal arithmetic below can never overflow its context precision.
_TRANSCRIPT_TIMESTAMP_RE = re.compile(
    r"(?:(?P<hours>\d{1,4}):)?(?P<minutes>\d{1,4}):(?P<seconds>\d{1,4}(?:\.\d{1,9})?)",
    re.ASCII,
)


@register.filter
def transcript_timestamp(value) -> str:
    """Trim a podlove transcript `HH:MM:SS.mmm` (or `MM:SS.mmm`) timestamp
    string to `MM:SS.D` — minute precision plus a tenth of a second.
    Hours fold into the minute count, so an episode running past one hour
    reads as `78:00.0`, not `1:18:00.0`. The whole timestamp is rounded to
    the nearest tenth (halves round up) before it is split, so `12:59.97`
    reads as `13:00.0`, never `12:60.0`. Returns the input untouched if
    the value isn't a recognisable, non-negative timestamp."""
    if not value:
        return ""
    match = _TRANSCRIPT_TIMESTAMP_RE.fullmatch(str(value).strip())
    if match is None:
        return str(value)
    hours = int(match["hours"] or 0)
    minutes = int(match["minutes"])
    secs = Decimal(match["seconds"])
    total = Decimal(hours * 3600 + minutes * 60) + secs
    tenths = int((total * 10).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    total_minutes, tenths = divmod(tenths, 600)
    whole_secs, tenth = divmod(tenths, 10)
    return f"{total_minutes:02d}:{whole_secs:02d}.{tenth}"


@register.filter
def has_speaker_labels(segments) -> bool:
    """True if any transcript segment carries a speaker label.

    Reads the sanitized segment list the transcript view hands the template,
    so an episode whose labels were stripped (no matching visible
    contributors) reads as label-free. The template uses this to decide
    between script-style rows (timestamp only on a speaker change) and the
    plain timestamp-on-every-line layout."""
    if not segments:
        return False
    return any(str(segment.get("speaker", "")).strip() for segment in segments)


@register.filter
def with_speaker_changes(segments):
    """Yield each transcript segment annotated with ``show_label`` — True only
    on the first segment of a new speaker run. Consecutive lines by the same
    person (and segments with no speaker) get ``show_label = False`` so the
    template prints a speaker cue once per run. A speaker resuming after an
    unlabelled gap (e.g. an ad read) counts as a new run and is labelled
    again."""
    rows = []
    previous = None
    for segment in segments or []:
        speaker = str(segment.get("speaker", "")).strip()
        row = dict(segment)
        row["show_label"] = bool(speaker) and speaker != previous
        rows.append(row)
        previous = speaker
    return rows


@register.filter
def platform_icon(name) -> str:
    """Return the static URL of the platform-icon SVG for the given name, or empty string."""
    if not isinstance(name, str):
        return ""
    slug = _PLATFORM_ICON_SLUGS.get(name.strip().lower())
    if not slug:
        return ""
    return static(f"django_chat/img/platforms/{slug}.svg")


@register.filter
def youtube_first(links):
    """Reorder a distribution-link iterable so the YouTube entry comes first."""
    items = list(links)
    for i, link in enumerate(items):
        if getattr(link, "name", None) == "YouTube":
            if i == 0:
                return items
            return [items[i], *items[:i], *items[i + 1 :]]
    return items


@register.filter
def star_glyphs(value, total: int = 5) -> str:
    """Render an integer rating as `value` filled `★` glyphs, clamped to
    `[0, total]`. The textual rating ("3 out of 5 stars") belongs in an
    `aria-label` on the surrounding element — these glyphs are visual
    decoration only."""
    try:
        n = int(value)
    except TypeError, ValueError:
        return ""
    return "★" * max(0, min(n, int(total)))


@register.filter
def split_amazon_audible(links):
    """Split the combined "Amazon Music and Audible" entry into two display links."""
    result = []
    for link in links:
        if getattr(link, "name", None) == _COMBINED_AMAZON_AUDIBLE_NAME:
            amazon_url = getattr(link, "url", "")
            result.append(SimpleNamespace(name=_AMAZON_MUSIC_DISPLAY_NAME, url=amazon_url))
            result.append(SimpleNamespace(name=_AUDIBLE_DISPLAY_NAME, url=_AUDIBLE_URL))
        else:
            result.append(link)
    return result
