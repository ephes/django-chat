"""Steps after importing a new Django Chat episode.

Contributors, speaker names and the guest's voice reference.

The operator guide is docs/new-episode.md. Each function reports what it did
or would do as plain lines, so the management commands stay thin.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from html.parser import HTMLParser
from typing import Any

from cast import models as cast_models
from cast.models import Audio, Episode
from cast.models import contributors as contributor_models
from cast.transcripts import known_speakers, parsing
from django.db import transaction
from django.utils.text import slugify

# Django model managers and reverse relations are opaque to the type checker.
EpisodeContributor: Any = cast_models.EpisodeContributor
Contributor: Any = contributor_models.Contributor
ContributorLink: Any = contributor_models.ContributorLink
ContributorVoiceReference: Any = contributor_models.ContributorVoiceReference

HOST_SLUGS = ("will-vincent", "carlton-gibson")
TITLE_GUEST_SEPARATORS = (" - ", " – ", " — ")
# A guest reference is an uninterrupted stretch of the guest in which no other
# speaker's voice reference scores above this similarity.
VOICE_REFERENCE_SECONDS = 30
VOICE_REFERENCE_MAX_OTHER_SIMILARITY = 0.3
VOICE_REFERENCE_MAX_GAP_SECONDS = 1.0
VOICE_REFERENCE_NOTE = (
    "Seeded from the public episode audio under the owner's standing decision of 2026-11-13; "
    "not consent obtained from the guest."
)


class NewEpisodeError(Exception):
    """A step cannot run safely; the message says what to check."""


def resolve_episode(reference: str) -> Any:
    """Find an episode by Wagtail page ID or slug."""
    episodes = (
        Episode.objects.filter(pk=int(reference))
        if reference.isdigit()
        else Episode.objects.filter(slug=reference)
    )
    episode = episodes.first()
    if episode is None:
        raise NewEpisodeError(f"No episode with page ID or slug {reference!r}.")
    return episode


def guest_name_from_title(title: str) -> str | None:
    """Django Chat titles end with the guest: ``Topic - Guest Name``."""
    for separator in TITLE_GUEST_SEPARATORS:
        if separator in title:
            name = title.rsplit(separator, 1)[1].strip()
            return name or None
    return None


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.urls.extend(value for name, value in attrs if name == "href" and value)


def show_note_links(episode: Any) -> list[str]:
    """Links of the rendered show notes, in order, without duplicates, entities decoded."""
    links: list[str] = []
    for block in episode.body:
        parser = _LinkParser()
        parser.feed(str(block.render()))
        parser.close()
        for url in parser.urls:
            url = url.strip()
            if url.startswith(("http://", "https://")) and url not in links:
                links.append(url)
    return links


@dataclass
class Assignment:
    contributor: Any
    role: str
    link: Any
    display_name: str
    slug: str

    def describe(self) -> str:
        link = self.link.url if self.link is not None else "no link"
        return f"{self.display_name} ({self.role}, {link})"


@dataclass
class PreparePlan:
    episode: Any
    assignments: list[Assignment]
    guest_url: str | None
    new_guest: bool
    already_prepared: bool
    lines: list[str] = field(default_factory=list)


def _host_assignment(episode: Any, slug: str) -> Assignment:
    host = Contributor.objects.filter(slug=slug).first()
    if host is None:
        raise NewEpisodeError(f"Host contributor {slug!r} is missing.")
    # The host's latest other episode decides the link, also when it had none.
    previous = (
        EpisodeContributor.objects.filter(contributor=host, role=EpisodeContributor.ROLE_HOST)
        .exclude(episode=episode)
        .select_related("link")
        .order_by("-episode__visible_date", "-pk")
        .first()
    )
    link = previous.link if previous is not None else host.links.first()
    return Assignment(host, EpisodeContributor.ROLE_HOST, link, host.display_name, host.slug)


def plan_prepare(episode: Any, *, guest_name: str | None, guest_url: str | None) -> PreparePlan:
    """Work out the guest and host assignments the transcript run needs."""
    if episode.has_unpublished_changes:
        # Assignments are written to the live page. Publishing a draft saved
        # before them would remove them again.
        raise NewEpisodeError(
            "The episode has an unpublished draft. Publish or discard it in Wagtail first."
        )
    audio = episode.podcast_audio
    if audio is None:
        raise NewEpisodeError("The episode has no podcast audio. Import it with audio first.")
    name = (guest_name or guest_name_from_title(episode.title) or "").strip()
    if not name:
        raise NewEpisodeError("The title names no guest. Pass --guest-name.")
    links = show_note_links(episode)
    slug = slugify(name)
    guest = Contributor.objects.filter(slug=slug).first()
    lines = [
        f"Episode: {episode.title} (page {episode.pk}, audio {audio.pk})",
        f"Guest: {name} (slug {slug})",
    ]
    if links:
        lines.append("Show note links (the guest's own site is usually the first):")
        lines.extend(f"  {url}" for url in links)
    guest_link: Any = None
    if guest is not None:
        lines.append("The guest exists already; their contributor record is reused.")
        if guest_url:
            guest_link = guest.links.filter(url=guest_url).first()
            if guest_link is None:
                raise NewEpisodeError(
                    f"{name} has no link {guest_url}. Add it in Wagtail "
                    "(Snippets > Contributors) or omit --guest-url."
                )
        else:
            guest_link = guest.links.first()
        url = guest_link.url if guest_link is not None else None
    else:
        url = guest_url or (links[0] if links else None)
        if not url:
            raise NewEpisodeError("The show notes have no link for the guest. Pass --guest-url.")
    assignments = [
        Assignment(
            guest,
            EpisodeContributor.ROLE_GUEST,
            guest_link,
            guest.display_name if guest else name,
            slug,
        ),
        *(_host_assignment(episode, host_slug) for host_slug in HOST_SLUGS),
    ]
    stored = list(
        EpisodeContributor.objects.filter(episode=episode)
        .select_related("link")
        .order_by("sort_order", "pk")
    )
    existing = [(assignment.contributor_id, assignment.role) for assignment in stored]
    wanted = [(a.contributor.pk if a.contributor else None, a.role) for a in assignments]
    already_prepared = existing == wanted
    if existing and not already_prepared:
        raise NewEpisodeError(
            "The episode already has other contributor assignments. Check them in Wagtail "
            "(episode page > Contributors) before preparing it."
        )
    if already_prepared:
        # Links stay as they are stored; the editors may have chosen others.
        for assignment, row in zip(assignments, stored, strict=True):
            assignment.link = row.link
        stored_link = assignments[0].link
        stored_url = stored_link.url if stored_link is not None else None
        if guest_url and stored_url != guest_url:
            raise NewEpisodeError(
                f"{name} is already assigned with "
                f"{f'the link {stored_url}' if stored_url else 'no link'}, not {guest_url}. "
                "Change the link in Wagtail (episode page > Contributors) or omit --guest-url."
            )
    lines.append("Contributors in order: " + "; ".join(a.describe() for a in assignments))
    if guest is None:
        lines.append(f"New guest contributor with website link {url}")
    lines.append(f"Diarization: {audio.transcript_diarization_mode} -> enabled")
    return PreparePlan(episode, assignments, url, guest is None, already_prepared, lines)


@transaction.atomic
def apply_prepare(plan: PreparePlan) -> None:
    """Create the guest when new, assign guest and hosts, enable diarization."""
    audio = plan.episode.podcast_audio
    assert audio is not None
    guest = plan.assignments[0]
    if plan.new_guest:
        contributor = Contributor.objects.create(
            display_name=guest.display_name,
            slug=guest.slug,
            visible=True,
            default_role=EpisodeContributor.ROLE_GUEST,
        )
        guest.contributor = contributor
        guest.link = ContributorLink.objects.create(
            contributor=contributor,
            service=ContributorLink.SERVICE_WEBSITE,
            url=plan.guest_url,
            sort_order=0,
        )
    if not plan.already_prepared:
        for sort_order, assignment in enumerate(plan.assignments):
            EpisodeContributor.objects.create(
                episode=plan.episode,
                contributor=assignment.contributor,
                role=assignment.role,
                link=assignment.link,
                sort_order=sort_order,
            )
    if audio.transcript_diarization_mode != Audio.TranscriptDiarizationMode.ENABLED:
        audio.transcript_diarization_mode = Audio.TranscriptDiarizationMode.ENABLED
        audio.save(update_fields=["transcript_diarization_mode"])


def _transcript(episode: Any) -> Any:
    audio = episode.podcast_audio
    transcript = getattr(audio, "transcript", None) if audio is not None else None
    if transcript is None or not transcript.speakers.name:
        raise NewEpisodeError(
            "The episode has no transcript with a speaker sidecar yet. Run the transcription first."
        )
    return transcript


def visible_contributor_names(episode: Any) -> set[str]:
    """Names the public transcript shows; it strips every other speaker label."""
    return {
        assignment.contributor.display_name
        for assignment in episode.contributor_assignments.select_related("contributor")
        if assignment.contributor is not None and assignment.contributor.visible
    }


def public_speakers(transcript: Any, names: set[str]) -> list[tuple[int | None, str]]:
    """Start and published speaker per Podlove passage: a label outside ``names`` counts as none."""
    rows = [row for row in transcript.podlove_data.get("transcripts", []) if isinstance(row, dict)]
    return [
        (row.get("start_ms"), speaker if (speaker := row.get("speaker") or "") in names else "")
        for row in rows
    ]


def passages_kept_without_name(transcript: Any) -> Counter[int | None]:
    """Passages per start for which an editor chose *No name* in the review."""
    return Counter(
        parsing.speaker_suggestion_start_ms(segment.get("start"))
        for segment in transcript.get_speaker_suggestions()
        if known_speakers.segment_has_reject_decision(segment)
    )


def apply_speakers(episode: Any) -> tuple[list[str], int]:
    """Apply the known-speaker suggestions and report who speaks how often.

    Returns the report lines and the number of passages without a speaker that
    no editor has decided to leave without a name.
    """
    transcript = _transcript(episode)
    transcript.apply_known_speaker_suggestions(smooth=False)
    transcript.refresh_from_db()
    contributor_names = visible_contributor_names(episode)
    passages = public_speakers(transcript, contributor_names)
    counts = Counter(speaker for _, speaker in passages if speaker)
    unnamed_starts = Counter(start for start, speaker in passages if not speaker)
    kept_without_name = (unnamed_starts & passages_kept_without_name(transcript)).total()
    unnamed = unnamed_starts.total() - kept_without_name
    summary = transcript.get_speaker_suggestion_summary()
    lines = [f"Passages: {len(passages)}"]
    lines.extend(f"  {name}: {count}" for name, count in counts.most_common())
    lines.append(f"  without a speaker: {unnamed}")
    if kept_without_name:
        lines.append(f"  set to No name in the review: {kept_without_name}")
    labels = summary.get("raw_diarization_labels")
    if isinstance(labels, dict):
        lines.append("Diarization labels:")
        for label, entry in labels.items():
            if isinstance(entry, dict):
                lines.append(
                    f"  {label}: {entry.get('seconds')} s, "
                    f"{entry.get('speaker') or 'no known speaker'}"
                )
    missing = sorted(contributor_names - set(counts))
    if missing:
        lines.append("Contributors with no passage: " + ", ".join(missing))
    return lines, unnamed


def _other_speaker_similarity(segment: dict[str, Any], name: str) -> float:
    candidates = segment.get("speaker_candidates") or []
    scores = [
        candidate.get("similarity", 0.0)
        for candidate in candidates
        if isinstance(candidate, dict) and candidate.get("speaker") != name
    ]
    numeric = [
        score for score in scores if isinstance(score, int | float) and not isinstance(score, bool)
    ]
    return max(numeric, default=0.0)


def find_voice_reference_range(transcript: Any, name: str) -> tuple[float, float] | None:
    """Earliest window of ``VOICE_REFERENCE_SECONDS`` in which only ``name`` speaks.

    The window is covered by passages published for ``name`` (Podlove), with
    gaps of at most ``VOICE_REFERENCE_MAX_GAP_SECONDS``, whose sidecar
    segments score no other speaker above ``VOICE_REFERENCE_MAX_OTHER_SIMILARITY``.
    No other published passage overlaps it.
    """
    other_similarity: dict[int, float] = {}
    for segment in transcript.get_speaker_suggestions():
        start = parsing.speaker_suggestion_start_ms(segment.get("start"))
        if start is not None:
            score = _other_speaker_similarity(segment, name)
            other_similarity[start] = max(score, other_similarity.get(start, 0.0))
    clean: list[tuple[int, int]] = []
    blocked: list[tuple[int, int]] = []
    for row in transcript.podlove_data.get("transcripts", []):
        if not isinstance(row, dict):
            continue
        start, end = row.get("start_ms"), row.get("end_ms")
        if not isinstance(start, int) or not isinstance(end, int) or end <= start:
            continue
        similarity = other_similarity.get(start)
        if (
            (row.get("speaker") or "") == name
            and similarity is not None
            and similarity <= VOICE_REFERENCE_MAX_OTHER_SIMILARITY
        ):
            clean.append((start, end))
            continue
        blocked.append((start, end))
    clean.sort()
    window = VOICE_REFERENCE_SECONDS * 1000
    max_gap = int(VOICE_REFERENCE_MAX_GAP_SECONDS * 1000)
    # A window starts with a clean passage or where another voice stops inside one.
    candidates = {start for start, _ in clean} | {
        end for _, end in blocked if any(start <= end < stop for start, stop in clean)
    }
    for begin in sorted(candidates):
        finish = begin + window
        if any(start < finish and end > begin for start, end in blocked):
            continue
        covered: int | None = None
        for start, end in clean:
            if end <= begin or start >= finish or (covered is not None and end <= covered):
                continue
            if covered is None:
                if start > begin:
                    break  # No guest speech at the start of the window.
                covered = end
            elif start - covered > max_gap:
                break
            else:
                covered = max(covered, end)
            if covered >= finish:
                return begin / 1000, finish / 1000
    return None


def seed_guest_voice_reference(episode: Any, *, apply: bool) -> list[str]:
    """Give the guest an approved source-range voice reference from this episode."""
    guests = [
        assignment.contributor
        for assignment in episode.contributor_assignments.select_related("contributor")
        if assignment.role == EpisodeContributor.ROLE_GUEST and assignment.contributor is not None
    ]
    if len(guests) != 1:
        raise NewEpisodeError(f"Expected one guest, found {len(guests)}. Seed references by hand.")
    guest = guests[0]
    # Any reference counts: a disabled one records a withdrawn decision.
    existing = ContributorVoiceReference.objects.filter(contributor=guest).first()
    if existing is not None:
        return [
            f"{guest.display_name} already has voice reference {existing.pk} "
            f"({existing.status}); no new one seeded."
        ]
    transcript = _transcript(episode)
    found = find_voice_reference_range(transcript, guest.display_name)
    if found is None:
        raise NewEpisodeError(
            f"No {VOICE_REFERENCE_SECONDS}-second stretch of {guest.display_name} "
            "without other voices. "
            "Pick a range in the transcript editor (Voice references)."
        )
    start, end = found
    audio_id = episode.podcast_audio.pk
    line = f"Voice reference for {guest.display_name}: audio {audio_id}, {start:.3f}-{end:.3f} s"
    if not apply:
        return [line + " (plan)"]
    reference = ContributorVoiceReference(
        contributor=guest,
        source_audio=episode.podcast_audio,
        source_episode=episode,
        start_seconds=Decimal(f"{start:.3f}"),
        end_seconds=Decimal(f"{end:.3f}"),
        status=ContributorVoiceReference.Status.APPROVED,
        consent_confirmed=True,
        notes=VOICE_REFERENCE_NOTE,
    )
    reference.clean()
    reference.save()
    return [line + f" (reference {reference.pk})"]
