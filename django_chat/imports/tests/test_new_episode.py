"""Tests for the commands that bring a new episode to a transcript with named speakers."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cast import models as cast_models
from cast.models import Audio, Episode
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.core.management.base import CommandError

from django_chat.imports import new_episode
from django_chat.imports.import_sample import ImportPlan
from django_chat.imports.management.commands import import_django_chat_new_episodes
from django_chat.imports.new_episode import (
    Contributor,
    ContributorLink,
    ContributorVoiceReference,
    EpisodeContributor,
)

Transcript: Any = cast_models.Transcript

NEW_SLUG = "freelancing-community-andrew-miller-seDEJ66s"
PREVIOUS_SLUG = "from-kenya-to-london-with-django-velda-kiara"
WILL, CARLTON, GUEST = "Will Vincent", "Carlton Gibson", "Andrew Miller"


@pytest.fixture()
def sample(sample_catalog_with_audio: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The private sidecar storage is resolved when the model loads, below the
    # repository's test media root; keep this module's sidecars in tmp_path.
    private = FileSystemStorage(location=tmp_path / "private")
    monkeypatch.setattr(Transcript._meta.get_field("speakers"), "storage", private)


def make_host(name: str, slug: str, url: str) -> tuple[Any, Any]:
    host = Contributor.objects.create(
        display_name=name, slug=slug, visible=True, default_role="host"
    )
    other = ContributorLink.objects.create(
        contributor=host, service="website", url=f"https://{slug}.example/", sort_order=0
    )
    link = ContributorLink.objects.create(
        contributor=host, service="mastodon", url=url, sort_order=1
    )
    return host, (link, other)


@pytest.fixture()
def hosts(sample: Any) -> dict[str, Any]:
    will, (will_link, _) = make_host(WILL, "will-vincent", "https://fosstodon.org/@wsvincent")
    carlton, (carlton_link, _) = make_host(
        CARLTON, "carlton-gibson", "https://chaos.social/@carlton"
    )
    previous = Episode.objects.get(slug=PREVIOUS_SLUG)
    EpisodeContributor.objects.create(
        episode=previous, contributor=will, role="host", link=will_link, sort_order=1
    )
    EpisodeContributor.objects.create(
        episode=previous, contributor=carlton, role="host", link=carlton_link, sort_order=2
    )
    return {"will": will_link, "carlton": carlton_link}


def run(*args: str) -> str:
    out = []

    class Out:
        def write(self, text: str) -> None:
            out.append(text)

        def flush(self) -> None:
            pass

    call_command(*args, stdout=Out())
    return "".join(out)


def assignments(episode: Episode) -> list[tuple[str, str, str | None]]:
    rows = EpisodeContributor.objects.filter(episode=episode).order_by("sort_order")
    return [
        (row.contributor.display_name, row.role, row.link.url if row.link else None) for row in rows
    ]


def test_guest_name_from_title() -> None:
    assert new_episode.guest_name_from_title("From Beginner to Member - Stephanie Goulet") == (
        "Stephanie Goulet"
    )
    assert new_episode.guest_name_from_title("A – B - Jane Doe") == "Jane Doe"
    assert new_episode.guest_name_from_title("How to Learn Django") is None
    assert new_episode.guest_name_from_title("Topic - ") is None


@pytest.mark.django_db
def test_prepare_plans_without_writing(hosts: dict[str, Any]) -> None:
    output = run("prepare_django_chat_episode", NEW_SLUG)

    assert "Guest: Andrew Miller (slug andrew-miller)" in output
    assert "https://www.akmiller.co.uk/" in output
    assert "Plan only" in output
    episode = Episode.objects.get(slug=NEW_SLUG)
    assert assignments(episode) == []
    assert not Contributor.objects.filter(slug="andrew-miller").exists()


@pytest.mark.django_db
def test_prepare_assigns_guest_and_hosts_and_enables_diarization(hosts: dict[str, Any]) -> None:
    episode = Episode.objects.get(slug=NEW_SLUG)

    run("prepare_django_chat_episode", str(episode.pk), "--apply")

    assert assignments(episode) == [
        (GUEST, "guest", "https://www.akmiller.co.uk/"),
        (WILL, "host", "https://fosstodon.org/@wsvincent"),
        (CARLTON, "host", "https://chaos.social/@carlton"),
    ]
    guest = Contributor.objects.get(slug="andrew-miller")
    assert guest.visible and guest.default_role == "guest"
    audio = Audio.objects.get(pk=episode.podcast_audio_id)
    assert audio.transcript_diarization_mode == Audio.TranscriptDiarizationMode.ENABLED

    # A second run changes nothing.
    output = run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    assert "already assigned" in output
    assert len(assignments(episode)) == 3


@pytest.mark.django_db
def test_prepare_takes_guest_name_and_url_from_options(hosts: dict[str, Any]) -> None:
    run(
        "prepare_django_chat_episode",
        NEW_SLUG,
        "--guest-name",
        "Andy Miller",
        "--guest-url",
        "https://github.com/nanorepublica",
        "--apply",
    )

    episode = Episode.objects.get(slug=NEW_SLUG)
    assert assignments(episode)[0] == ("Andy Miller", "guest", "https://github.com/nanorepublica")


@pytest.mark.django_db
def test_prepare_reuses_an_existing_guest(hosts: dict[str, Any]) -> None:
    guest = Contributor.objects.create(display_name=GUEST, slug="andrew-miller", visible=True)
    ContributorLink.objects.create(contributor=guest, service="website", url="https://am.example/")

    run("prepare_django_chat_episode", NEW_SLUG, "--apply")

    episode = Episode.objects.get(slug=NEW_SLUG)
    assert assignments(episode)[0] == (GUEST, "guest", "https://am.example/")
    assert Contributor.objects.filter(slug="andrew-miller").count() == 1
    with pytest.raises(CommandError, match="has no link"):
        run("prepare_django_chat_episode", NEW_SLUG, "--guest-url", "https://other.example/")


@pytest.mark.django_db
def test_prepare_again_shows_the_stored_links(hosts: dict[str, Any]) -> None:
    guest = Contributor.objects.create(display_name=GUEST, slug="andrew-miller", visible=True)
    for sort_order, name in enumerate(("first", "second")):
        ContributorLink.objects.create(
            contributor=guest,
            service="website",
            url=f"https://{name}.example/",
            sort_order=sort_order,
        )
    second = ("--guest-url", "https://second.example/")
    run("prepare_django_chat_episode", NEW_SLUG, *second, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    stored = assignments(episode)
    assert stored[0] == (GUEST, "guest", "https://second.example/")

    # Without the option the plan names the stored link, not the guest's first one.
    for options in ([], ["--apply"], second):
        output = run("prepare_django_chat_episode", NEW_SLUG, *options)
        assert "Andrew Miller (guest, https://second.example/)" in output

    # Another link has to be chosen in Wagtail; the command says so.
    for options in ([], ["--apply"]):
        with pytest.raises(CommandError) as error:
            run(
                "prepare_django_chat_episode",
                NEW_SLUG,
                "--guest-url",
                "https://first.example/",
                *options,
            )
        assert "with the link https://second.example/, not https://first.example/" in str(
            error.value
        )
        assert "in Wagtail" in str(error.value)
    assert assignments(episode) == stored


@pytest.mark.django_db
def test_prepare_refuses_other_existing_assignments(hosts: dict[str, Any]) -> None:
    episode = Episode.objects.get(slug=NEW_SLUG)
    EpisodeContributor.objects.create(
        episode=episode, contributor=Contributor.objects.get(slug="will-vincent"), role="host"
    )

    with pytest.raises(CommandError, match="other contributor assignments"):
        run("prepare_django_chat_episode", NEW_SLUG, "--apply")


@pytest.mark.django_db
def test_prepare_refuses_an_unpublished_draft(hosts: dict[str, Any]) -> None:
    episode = Episode.objects.get(slug=NEW_SLUG)
    episode.search_description = "Draft"
    revision = episode.save_revision()

    for options in ([], ["--apply"]):
        with pytest.raises(CommandError, match="unpublished draft"):
            run("prepare_django_chat_episode", NEW_SLUG, *options)
    assert assignments(episode) == []

    # After publishing the draft the assignments survive the next edit.
    revision.publish()
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    page = Episode.objects.get(pk=episode.pk).get_latest_revision_as_object()
    page.title = "Typo fixed"
    page.save_revision().publish()
    assert len(assignments(episode)) == 3


@pytest.mark.django_db
def test_prepare_needs_a_guest_name(hosts: dict[str, Any]) -> None:
    with pytest.raises(CommandError, match="names no guest"):
        run("prepare_django_chat_episode", "how-to-learn-django")
    with pytest.raises(CommandError, match="No episode"):
        run("prepare_django_chat_episode", "missing-episode")


def segment(start: float, end: float, label: str, speaker: str | None, **candidates: float) -> dict:
    return {
        "start": start,
        "end": end,
        "speaker": speaker,
        "speaker_uncertain": speaker is None,
        "raw_diarization_speaker": label,
        "speaker_candidates": [
            {"speaker": name, "similarity": value} for name, value in candidates.items()
        ],
    }


def host_segments(start: float, label: str, name: str) -> list[dict]:
    return [segment(start + i, start + i + 1, label, name) for i in range(5)]


def guest_segments(start: float, count: int, length: float, **candidates: float) -> list[dict]:
    return [
        segment(start + i * length, start + (i + 1) * length, "Speaker 3", None, **candidates)
        for i in range(count)
    ]


def attach_transcript(episode: Episode, segments: list[dict]) -> Transcript:
    labels = {
        "Speaker 1": {"speaker": WILL, "seconds": 5.0},
        "Speaker 2": {"speaker": CARLTON, "seconds": 5.0},
        "Speaker 3": {"speaker": None, "seconds": 300.0},
        "Speaker 4": {"speaker": None, "seconds": 2.0},
    }
    sidecar = {
        "summary": {"known_speakers": [WILL, CARLTON], "raw_diarization_labels": labels},
        "segments": segments,
    }
    podlove = {
        "transcripts": [
            {
                "start_ms": round(item["start"] * 1000),
                "end_ms": round(item["end"] * 1000),
                "speaker": "",
                "voice": "",
                "text": "x",
            }
            for item in segments
        ]
    }
    transcript = Transcript.objects.create(audio=episode.podcast_audio)
    transcript.podlove.save("t.podlove.json", ContentFile(json.dumps(podlove).encode()), save=False)
    transcript.speakers.save(
        "t.speakers.json", ContentFile(json.dumps(sidecar).encode()), save=False
    )
    transcript.save()
    return transcript


@pytest.mark.django_db
def test_apply_speakers_names_a_split_guest_and_seeds_the_reference(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    segments = (
        host_segments(0, "Speaker 1", WILL)
        + host_segments(5, "Speaker 2", CARLTON)
        # A host scores too high in the first stretch, so the reference starts later.
        + guest_segments(10, 2, 10.0, **{WILL: 0.45})
        + guest_segments(30, 4, 10.0, **{WILL: 0.1, CARLTON: 0.2})
        + [segment(70, 71, "Speaker 4", None)]
    )
    transcript = attach_transcript(episode, segments)

    output = run("apply_django_chat_speakers", NEW_SLUG)

    assert f"{GUEST}: 6" in output
    assert "without a speaker: 1" in output
    assert f"/transcript/edit/{transcript.pk}/" in output
    assert "review_filter=unnamed" in output
    with pytest.raises(CommandError, match="Passages without a speaker remain"):
        run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")
    assert not ContributorVoiceReference.objects.exists()

    # The editor names the remaining passage in the review.
    transcript.refresh_from_db()
    transcript.save_known_speaker_editor_decisions({16: {"action": "correct", "speaker": WILL}})
    output = run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")

    assert "without a speaker: 0" in output
    reference = ContributorVoiceReference.objects.get()
    assert reference.contributor.slug == "andrew-miller"
    assert (float(reference.start_seconds), float(reference.end_seconds)) == (30.0, 60.0)
    assert reference.status == ContributorVoiceReference.Status.APPROVED
    assert reference.consent_confirmed
    assert reference.source_episode_id == episode.pk

    output = run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")
    assert "already has voice reference" in output and "(approved)" in output
    assert ContributorVoiceReference.objects.count() == 1


@pytest.mark.django_db
def test_seed_accepts_passages_an_editor_left_without_a_name(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    transcript = attach_transcript(
        episode,
        host_segments(0, "Speaker 1", WILL)
        + host_segments(5, "Speaker 2", CARLTON)
        + guest_segments(10, 4, 10.0)
        # A jingle and an unreviewed passage.
        + [segment(50, 51, "Speaker 4", None), segment(51, 52, "Speaker 4", None)],
    )
    transcript.save_known_speaker_editor_decisions({14: {"action": "reject", "speaker": ""}})

    output = run("apply_django_chat_speakers", NEW_SLUG)
    assert "without a speaker: 1" in output
    assert "set to No name in the review: 1" in output
    with pytest.raises(CommandError, match="Passages without a speaker remain"):
        run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")

    transcript.refresh_from_db()
    transcript.save_known_speaker_editor_decisions({15: {"action": "reject", "speaker": ""}})
    output = run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")

    assert "without a speaker: 0" in output
    reference = ContributorVoiceReference.objects.get()
    assert (float(reference.start_seconds), float(reference.end_seconds)) == (10.0, 40.0)


@pytest.mark.django_db
def test_seed_refuses_without_a_clean_stretch(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    segments = (
        host_segments(0, "Speaker 1", WILL)
        + host_segments(5, "Speaker 2", CARLTON)
        + guest_segments(10, 2, 10.0)
        # A gap of more than a second breaks the stretch.
        + guest_segments(32, 2, 10.0)
    )
    attach_transcript(episode, segments)

    with pytest.raises(CommandError, match="No 30-second stretch"):
        run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")


@pytest.mark.django_db
def test_apply_speakers_needs_a_transcript(hosts: dict[str, Any]) -> None:
    with pytest.raises(CommandError, match="no transcript"):
        run("apply_django_chat_speakers", NEW_SLUG)


def fake_catalog(*guids: str, detail: bool = True) -> Any:
    episodes = [
        SimpleNamespace(
            rss_guid=guid,
            title=f"Episode {guid}",
            simplecast=SimpleNamespace(source_kind="detail" if detail else "list"),
        )
        for guid in guids
    ]
    return SimpleNamespace(
        source_data=SimpleNamespace(episodes=episodes), failed_podcast_requests=()
    )


@pytest.fixture()
def catalog_calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"catalog": fake_catalog("a", "b"), "hidden": ()}
    command = import_django_chat_new_episodes

    def load(timeout: float, max_episodes: int) -> Any:
        calls["max_episodes"] = max_episodes
        return calls["catalog"]

    def dry_run(catalog: Any) -> ImportPlan:
        calls["dry_run"] = catalog
        return ImportPlan(2, 2, 2, 0, 1234, episodes_hidden=calls["hidden"])

    def import_catalog(catalog: Any, **kwargs: Any) -> Any:
        calls["import"] = kwargs
        result = SimpleNamespace(
            episodes_created=2,
            audio_copied=2,
            episodes_hidden=calls["hidden"],
            hidden_episodes_still_live=(),
        )
        return SimpleNamespace(import_result=result)

    monkeypatch.setattr(command, "load_live_catalog_source_data", load)
    monkeypatch.setattr(command, "dry_run_catalog_import", dry_run)
    monkeypatch.setattr(command, "import_django_chat_catalog", import_catalog)
    return calls


def test_import_new_episodes_plans_by_default(catalog_calls: dict[str, Any]) -> None:
    output = run("import_django_chat_new_episodes", "--guid", "a", "--guid", "b")

    assert catalog_calls["max_episodes"] == 2
    assert "a Episode a" in output and "ImportPlan(" in output and "Plan only" in output
    assert "hidden in Simplecast" not in output
    assert "import" not in catalog_calls


def test_import_new_episodes_applies(catalog_calls: dict[str, Any]) -> None:
    output = run("import_django_chat_new_episodes", "--guid", "a", "--guid", "b", "--apply")

    assert catalog_calls["import"]["copy_audio"] is True
    assert "Episodes created: 2. Audio files copied: 2." in output


@pytest.mark.parametrize("options", [[], ["--apply"]])
def test_import_new_episodes_names_hidden_episodes(
    catalog_calls: dict[str, Any], options: list[str]
) -> None:
    catalog_calls["hidden"] = ("Episode b",)

    output = run("import_django_chat_new_episodes", "--guid", "a", "--guid", "b", *options)

    assert "1 episode(s) hidden in Simplecast skipped: Episode b\n" in output


def test_import_new_episodes_refuses_another_selection(catalog_calls: dict[str, Any]) -> None:
    with pytest.raises(CommandError, match="newest feed entries are a, b"):
        run("import_django_chat_new_episodes", "--guid", "a", "--guid", "c", "--apply")
    catalog_calls["catalog"] = fake_catalog("a", detail=False)
    with pytest.raises(CommandError, match="Simplecast detail record is missing"):
        run("import_django_chat_new_episodes", "--guid", "a")
    catalog_calls["catalog"] = fake_catalog("a")
    catalog_calls["catalog"].failed_podcast_requests = ("site", "distribution channels")
    for options in ([], ["--apply"]):
        with pytest.raises(CommandError, match="failed: site, distribution channels"):
            run("import_django_chat_new_episodes", "--guid", "a", *options)
    assert "import" not in catalog_calls
    assert "dry_run" not in catalog_calls


def test_import_new_episodes_refuses_abbreviated_apply(catalog_calls: dict[str, Any]) -> None:
    # The staging recipe backs up only on the literal --apply.
    with pytest.raises(CommandError, match="unrecognized arguments: --app"):
        run("import_django_chat_new_episodes", "--guid", "a", "--guid", "b", "--app")
    assert "import" not in catalog_calls


@pytest.mark.django_db
def test_show_note_links_decode_entities(
    hosts: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Block:
        def render(self) -> str:
            return (
                '<p><a href="https://a.example/?x=1&amp;y=2">A</a> <a href="/local">L</a>'
                '<a href="https://a.example/?x=1&amp;y=2">again</a> <a>no href</a></p>'
            )

    episode = SimpleNamespace(body=[Block(), Block()])

    assert new_episode.show_note_links(episode) == ["https://a.example/?x=1&y=2"]


@pytest.mark.django_db
def test_prepare_takes_the_host_link_of_the_latest_episode(hosts: dict[str, Any]) -> None:
    will = Contributor.objects.get(slug="will-vincent")
    latest = Episode.objects.get(slug="how-to-learn-django")
    latest.visible_date = Episode.objects.get(slug=PREVIOUS_SLUG).visible_date.replace(year=2030)
    latest.save()
    EpisodeContributor.objects.create(episode=latest, contributor=will, role="host", link=None)

    run("prepare_django_chat_episode", NEW_SLUG, "--apply")

    episode = Episode.objects.get(slug=NEW_SLUG)
    assert assignments(episode)[1] == (WILL, "host", None)
    assert assignments(episode)[2] == (CARLTON, "host", "https://chaos.social/@carlton")


@pytest.mark.django_db
def test_apply_speakers_counts_hidden_labels_as_unnamed(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    transcript = attach_transcript(
        episode, host_segments(0, "Speaker 1", WILL) + host_segments(5, "Speaker 2", CARLTON)
    )
    podlove = transcript.podlove_data
    podlove["transcripts"][0]["speaker"] = "Speaker 4"
    transcript.podlove.save("t.podlove.json", ContentFile(json.dumps(podlove).encode()))
    # The host is hidden, so the public transcript strips his name too.
    Contributor.objects.filter(slug="carlton-gibson").update(visible=False)

    output = run("apply_django_chat_speakers", NEW_SLUG)

    assert f"{WILL}: 5" in output
    assert "without a speaker: 5" in output


@pytest.mark.django_db
def test_seed_respects_a_withdrawn_reference(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    attach_transcript(
        episode,
        host_segments(0, "Speaker 1", WILL)
        + host_segments(5, "Speaker 2", CARLTON)
        + guest_segments(10, 4, 10.0),
    )
    guest = Contributor.objects.get(slug="andrew-miller")
    disabled = ContributorVoiceReference.objects.create(
        contributor=guest,
        source_audio=episode.podcast_audio,
        start_seconds=0,
        end_seconds=30,
        status=ContributorVoiceReference.Status.DISABLED,
    )

    output = run("apply_django_chat_speakers", NEW_SLUG, "--seed-guest-voice-reference")

    assert f"already has voice reference {disabled.pk} (disabled)" in output
    assert ContributorVoiceReference.objects.count() == 1


@pytest.mark.django_db
def test_voice_reference_window_overlaps_no_other_passage(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    segments = (
        host_segments(0, "Speaker 1", WILL)
        + host_segments(5, "Speaker 2", CARLTON)
        # Will talks until 12 s, into the first guest passage.
        + [segment(9.5, 12, "Speaker 1", WILL)]
        + guest_segments(10, 3, 10.0)
        + guest_segments(40, 4, 10.0)
    )
    transcript = attach_transcript(episode, segments)
    transcript.apply_known_speaker_suggestions(smooth=False)
    transcript.refresh_from_db()

    # The window starts where Will stops, inside the first guest passage.
    assert new_episode.find_voice_reference_range(transcript, GUEST) == (12.0, 42.0)

    # A published host passage without a sidecar segment blocks the window too.
    podlove = transcript.podlove_data
    podlove["transcripts"].append(
        {"start_ms": 18000, "end_ms": 19000, "speaker": WILL, "voice": WILL, "text": "Yes."}
    )
    podlove["transcripts"].sort(key=lambda row: row["start_ms"])
    transcript.podlove.save("t.podlove.json", ContentFile(json.dumps(podlove).encode()))
    transcript.refresh_from_db()

    assert new_episode.find_voice_reference_range(transcript, GUEST) == (19.0, 49.0)


@pytest.mark.django_db
def test_voice_reference_window_starts_with_guest_speech(hosts: dict[str, Any]) -> None:
    run("prepare_django_chat_episode", NEW_SLUG, "--apply")
    episode = Episode.objects.get(slug=NEW_SLUG)
    segments = (
        host_segments(0, "Speaker 1", WILL)
        + host_segments(5, "Speaker 2", CARLTON)
        # Silence from 10 to 10.5 s, then 29.5 s of guest and 10 s more.
        + [segment(10.5, 40, "Speaker 3", None), segment(40, 50, "Speaker 3", None)]
    )
    transcript = attach_transcript(episode, segments)
    transcript.apply_known_speaker_suggestions(smooth=False)
    transcript.refresh_from_db()

    # Not 10.0-40.0 s: the window must not start in the pause before the guest.
    assert new_episode.find_voice_reference_range(transcript, GUEST) == (10.5, 40.5)
