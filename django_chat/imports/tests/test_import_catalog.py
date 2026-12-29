from __future__ import annotations

import threading
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any, cast

import pytest
from cast.models import Audio, Episode, Podcast, Season
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from django_chat.imports import import_sample
from django_chat.imports.import_catalog import (
    CatalogSourceData,
    CatalogSourceFetchSummary,
    build_import_plan,
    import_django_chat_catalog,
    load_live_catalog_source_data,
)
from django_chat.imports.import_sample import (
    DownloadedAudioFile,
    ImportSourceData,
    import_django_chat_source_data,
    load_sample_source_data,
)
from django_chat.imports.models import (
    EpisodeAudioImportMetadata,
    EpisodeSourceMetadata,
    PodcastSourceLink,
    PodcastSourceMetadata,
)
from django_chat.imports.source_data import (
    RSS_FEED_URL,
    SIMPLECAST_DISTRIBUTION_CHANNELS_URL,
    SIMPLECAST_EPISODES_URL,
    SIMPLECAST_PODCAST_URL,
    RssEnclosure,
    RssEpisode,
    merge_episode_sources,
)
from django_chat.imports.tests.test_catalog_boundaries import artwork


def test_live_catalog_loader_follows_simplecast_pagination_and_details() -> None:
    json_fetcher = FakeCatalogJsonFetcher()

    catalog = load_live_catalog_source_data(
        timeout=12.5,
        max_episodes=3,
        simplecast_page_size=2,
        text_fetcher=lambda _url, _timeout: _rss_xml(3),
        json_fetcher=json_fetcher,
    )

    assert catalog.fetch_summary.rss_episode_count == 3
    assert catalog.fetch_summary.simplecast_page_count == 2
    assert catalog.fetch_summary.simplecast_list_episode_count == 3
    assert catalog.fetch_summary.simplecast_detail_episode_count == 3
    assert catalog.fetch_summary.source_link_count == 2
    assert len(catalog.source_data.episodes) == 3
    assert [episode.episode_number for episode in catalog.source_data.episodes] == [3, 2, 1]
    assert all(episode.simplecast is not None for episode in catalog.source_data.episodes)
    assert any(
        url.startswith(SIMPLECAST_EPISODES_URL) and "limit=2" in url for url in json_fetcher.urls
    )
    assert "https://api.simplecast.com/page-2" in json_fetcher.urls


def test_live_catalog_loader_fetches_episode_details_concurrently_in_order() -> None:
    json_fetcher = ConcurrentDetailJsonFetcher(failing_numbers={2})

    catalog = load_live_catalog_source_data(
        max_episodes=3,
        simplecast_page_size=2,
        text_fetcher=lambda _url, _timeout: _rss_xml(3),
        json_fetcher=json_fetcher,
    )

    # All three detail requests were in flight at once (the barrier would
    # break and raise if they ran one after another).
    assert json_fetcher.barrier.broken is False
    assert catalog.fetch_summary.simplecast_detail_episode_count == 2
    kinds = {
        episode.episode_number: episode.simplecast.source_kind
        for episode in catalog.source_data.episodes
        if episode.simplecast is not None
    }
    # A failed detail falls back to the list copy, as before.
    assert kinds == {3: "detail", 2: "list", 1: "detail"}


def test_live_catalog_loader_falls_back_to_rss_when_simplecast_is_unavailable() -> None:
    catalog = load_live_catalog_source_data(
        max_episodes=2,
        text_fetcher=lambda _url, _timeout: _rss_xml(2),
        json_fetcher=FailingJsonFetcher(),
    )

    assert catalog.fetch_summary.rss_episode_count == 2
    assert catalog.fetch_summary.simplecast_page_count == 0
    assert catalog.fetch_summary.simplecast_list_episode_count == 0
    assert len(catalog.source_data.episodes) == 2
    assert all(episode.simplecast is None for episode in catalog.source_data.episodes)
    assert catalog.episode_list_failed
    assert catalog.failed_podcast_requests == ("podcast",)
    assert not catalog.source_data.podcast_complete


EPISODE_LIST = f"{SIMPLECAST_EPISODES_URL}*"
EPISODE_DETAILS = "https://api.simplecast.com/episodes/episode-*"
SITE = "https://api.simplecast.com/sites/site-id"
SECOND_PAGE = "https://api.simplecast.com/page-2"


def _load_with_outage(*broken: str, **kwargs: Any) -> CatalogSourceData:
    return load_live_catalog_source_data(
        max_episodes=3,
        simplecast_page_size=2,
        text_fetcher=lambda _url, _timeout: _rss_xml(3),
        json_fetcher=OutageJsonFetcher(*broken),
        **kwargs,
    )


def _episode_state() -> tuple[list[Any], list[Any]]:
    return (
        [
            {**row, "body": str(row["body"])}
            for row in Episode.objects.order_by("pk").values("slug", "title", "body", "keywords")
        ],
        [
            {name: value for name, value in row.items() if name != "last_imported_at"}
            for row in EpisodeSourceMetadata.objects.order_by("pk").values()
        ],
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("broken", "max_pages", "kept"),
    [
        (EPISODE_LIST, None, 3),
        (SECOND_PAGE, None, 1),
        (EPISODE_DETAILS, None, 3),
        ("", 1, 1),
    ],
)
def test_missing_simplecast_data_leaves_known_episodes_unchanged(
    broken: str, max_pages: int | None, kept: int, tmp_path: Path
) -> None:
    with override_settings(MEDIA_ROOT=tmp_path):
        import_django_chat_catalog(
            _load_with_outage(), copy_audio=True, audio_downloader=FakeStreamingAudioDownloader()
        )
        before = _episode_state()

        result = import_django_chat_catalog(
            _load_with_outage(broken, simplecast_max_pages=max_pages),
            copy_audio=True,
            audio_downloader=FailingStreamingAudioDownloader(),
        ).import_result

    assert _episode_state() == before
    assert len(result.episodes_kept) == kept
    assert "catalog-episode-1" in result.episodes_kept
    assert (result.audio_copied, result.audio_skipped) == (0, 3)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("simplecast_audio_file_url", "https://cdn.simplecast.test/3.mp3"),
        ("audio_file_size", 1234),
        ("simplecast_long_description_html", "<p>Notes</p>"),
        ("simplecast_transcript_html", "<p>Transcript</p>"),
    ],
)
def test_any_stored_detail_field_protects_from_a_list_copy(field: str, value: Any) -> None:
    import_django_chat_source_data(_load_with_outage(EPISODE_DETAILS).source_data)
    EpisodeSourceMetadata.objects.filter(episode_number=3).update(**{field: value})

    result = import_django_chat_catalog(_load_with_outage(EPISODE_DETAILS)).import_result

    assert result.episodes_kept == ("catalog-episode-3",)
    assert getattr(EpisodeSourceMetadata.objects.get(episode_number=3), field) == value


@pytest.mark.django_db
def test_known_episode_without_stored_simplecast_data_still_follows_the_source() -> None:
    first = import_django_chat_source_data(_load_with_outage(EPISODE_LIST).source_data)
    assert first.episodes_created == 3

    # List data is more than RSS alone, and the detail record more than both.
    listed = import_django_chat_catalog(_load_with_outage(EPISODE_DETAILS)).import_result
    assert listed.episodes_kept == ()
    assert Episode.objects.filter(slug="catalog-episode-3").exists()
    complete = import_django_chat_catalog(_load_with_outage()).import_result
    assert complete.episodes_kept == ()
    metadata = EpisodeSourceMetadata.objects.get(episode_number=3)
    assert metadata.simplecast_audio_file_url == "https://cdn.simplecast.test/3.mp3"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "outage",
    [
        # In the RSS feed, but not in the Simplecast list yet.
        {"simplecast_max_pages": 1},
        # Listed, but the request for its detail record failed.
        {"broken": "https://api.simplecast.com/episodes/episode-1"},
    ],
)
def test_new_episode_without_detail_record_waits_for_the_next_import(
    monkeypatch: Any, outage: dict[str, Any]
) -> None:
    def load(**_kwargs: Any) -> CatalogSourceData:
        options = dict(outage)
        return _load_with_outage(options.pop("broken", ""), **options)

    monkeypatch.setattr(
        "django_chat.imports.management.commands.import_django_chat_catalog."
        "load_live_catalog_source_data",
        load,
    )
    for options, count in ((["--dry-run"], 0), ([], 2)):
        stdout = StringIO()
        call_command("import_django_chat_catalog", *options, stdout=stdout)
        assert "1 new episode(s) not imported" in stdout.getvalue()
        assert "rerun the import later: Catalog Episode 1\n" in stdout.getvalue()
        assert Episode.objects.count() == EpisodeSourceMetadata.objects.count() == count
    assert "episodes_created=2" in stdout.getvalue()
    assert "episodes_skipped=1" in stdout.getvalue()

    outage.clear()
    stdout = StringIO()
    call_command("import_django_chat_catalog", stdout=stdout)

    assert "not imported" not in stdout.getvalue()
    episode = Episode.objects.get(episode_number=1)
    assert episode.slug == "catalog-episode-1"
    assert [block.block_type for block in episode.body] == ["overview", "detail"]


def _load_with_hidden(number: int) -> CatalogSourceData:
    class HiddenEpisodeJsonFetcher(FakeCatalogJsonFetcher):
        def __call__(self, source_url: str, _timeout: float) -> dict[str, Any]:
            payload = super().__call__(source_url, _timeout)
            for episode in [payload, *payload.get("collection", [])]:
                if episode.get("id") == f"episode-{number}":
                    episode.update(is_hidden=True, title="Hidden title")
            return payload

    return load_live_catalog_source_data(
        max_episodes=3,
        simplecast_page_size=2,
        text_fetcher=lambda _url, _timeout: _rss_xml(3),
        json_fetcher=HiddenEpisodeJsonFetcher(),
    )


def _load_with_hidden_flags(*, listed: bool | None, detail: bool | None) -> CatalogSourceData:
    class HiddenFlagsJsonFetcher(FakeCatalogJsonFetcher):
        def __call__(self, source_url: str, _timeout: float) -> dict[str, Any]:
            payload = super().__call__(source_url, _timeout)
            for episode in payload.get("collection", []):
                if episode.get("id") == "episode-3":
                    episode["is_hidden"] = listed
            if payload.get("id") == "episode-3":
                payload["is_hidden"] = detail
            return payload

    return load_live_catalog_source_data(
        max_episodes=3,
        simplecast_page_size=2,
        text_fetcher=lambda _url, _timeout: _rss_xml(3),
        json_fetcher=HiddenFlagsJsonFetcher(),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("listed", "detail"), [(True, None), (True, False), (None, True), (False, True)]
)
def test_hidden_flag_of_either_simplecast_copy_keeps_the_episode_out(
    listed: bool | None, detail: bool | None
) -> None:
    result = import_django_chat_catalog(
        _load_with_hidden_flags(listed=listed, detail=detail)
    ).import_result

    assert result.episodes_hidden == ("Catalog Episode 3",)
    assert not Episode.objects.filter(episode_number=3).exists()


def _edit_page(page: Any, action: str) -> None:
    if action == "unpublish":
        page.unpublish()
        return
    page.title = "Edited title"
    revision = page.save_revision()
    if action == "publish":
        revision.publish()


def _editorial_state(page: Any) -> dict[str, Any]:
    fields = ("title", "live", "latest_revision_id", "live_revision_id", "has_unpublished_changes")
    return type(page).objects.values(*fields).get(pk=page.pk)


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["publish", "draft", "unpublish"])
@pytest.mark.parametrize(
    ("model", "update"), [(Episode, "_update_episode_page"), (Podcast, "_update_podcast_page")]
)
def test_edit_made_after_the_import_read_the_page_is_kept(
    monkeypatch: Any, tmp_path: Path, model: Any, update: str, action: str
) -> None:
    with override_settings(MEDIA_ROOT=tmp_path):
        import_django_chat_catalog(
            _load_with_outage(), copy_audio=True, audio_downloader=FakeStreamingAudioDownloader()
        )
    original = getattr(import_sample, update)
    edited: list[dict[str, Any]] = []

    def edit_first(page: Any, *args: Any, **kwargs: Any) -> None:
        if not edited:
            _edit_page(model.objects.get(pk=page.pk), action)
            edited.append(_editorial_state(page))
        original(page, *args, **kwargs)

    monkeypatch.setattr(import_sample, update, edit_first)
    import_django_chat_catalog(_load_with_outage())

    page = model.objects.get(title=edited[0]["title"])
    assert _editorial_state(page) == edited[0]
    assert page.live is (action != "unpublish")


@pytest.mark.django_db
def test_next_number_an_editor_sets_during_the_import_is_kept(monkeypatch: Any) -> None:
    import_django_chat_catalog(_load_with_hidden(3))
    podcast = Podcast.objects.get()
    podcast.save_revision()
    original = import_sample._update_podcast_automatic_numbering

    def edit_first(page: Any) -> None:
        Podcast.objects.filter(pk=page.pk).update(next_episode_number=250)
        original(page)

    monkeypatch.setattr(import_sample, "_update_podcast_automatic_numbering", edit_first)
    # Adds episode 3, so the number read at the start is too low.
    import_django_chat_catalog(_load_with_outage())

    podcast.refresh_from_db()
    assert cast(Any, podcast).next_episode_number == 250


@pytest.mark.django_db
def test_podcast_edit_made_while_the_cover_is_attached_is_kept(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import_django_chat_catalog(_load_with_outage())
    original = import_sample._ensure_podcast_cover_image
    edited: list[dict[str, Any]] = []

    def edit_first(podcast: Any, *args: Any) -> None:
        _edit_page(Podcast.objects.get(pk=podcast.pk), "publish")
        edited.append(_editorial_state(podcast))
        original(podcast, *args)

    monkeypatch.setattr(import_sample, "_ensure_podcast_cover_image", edit_first)
    with override_settings(MEDIA_ROOT=tmp_path):
        import_django_chat_source_data(
            replace(
                _load_with_outage().source_data,
                rss_podcast=replace(
                    _load_with_outage().source_data.rss_podcast,
                    image_url="https://image.simplecastcdn.com/show.png",
                ),
            ),
            cover_image_downloader=lambda _url: artwork(),
        )

    podcast = cast(Any, Podcast.objects.get())
    assert _editorial_state(podcast) == edited[0]
    assert podcast.cover_image_id is not None


def _run_catalog_command(monkeypatch: Any, catalog: CatalogSourceData, *options: str) -> str:
    monkeypatch.setattr(
        "django_chat.imports.management.commands.import_django_chat_catalog."
        "load_live_catalog_source_data",
        lambda **_kwargs: catalog,
    )
    stdout = StringIO()
    call_command("import_django_chat_catalog", *options, stdout=stdout)
    return stdout.getvalue()


@pytest.mark.django_db
def test_new_episode_hidden_in_simplecast_is_not_imported(monkeypatch: Any) -> None:
    for options, count in ((["--dry-run"], 0), ([], 2)):
        output = _run_catalog_command(monkeypatch, _load_with_hidden(3), *options)
        assert "1 episode(s) hidden in Simplecast skipped: Hidden title\n" in output
        assert "still public" not in output
        assert Episode.objects.count() == EpisodeSourceMetadata.objects.count() == count
    assert "episodes_hidden=1" in output
    assert not Episode.objects.filter(episode_number=3).exists()

    # Shown again at the source: the next run imports it.
    output = _run_catalog_command(monkeypatch, _load_with_outage())
    assert "hidden in Simplecast" not in output
    assert Episode.objects.get(episode_number=3).live


@pytest.mark.django_db
def test_known_episode_hidden_later_stays_unchanged_and_is_named(
    monkeypatch: Any, tmp_path: Path
) -> None:
    with override_settings(MEDIA_ROOT=tmp_path):
        import_django_chat_catalog(_load_with_outage())
        before = _episode_state()

        output = _run_catalog_command(monkeypatch, _load_with_hidden(3))
        assert _episode_state() == before
        assert "1 episode(s) hidden in Simplecast skipped: Hidden title\n" in output
        assert "still public on this site" in output
        assert "unpublish them in Wagtail to hide them here: catalog-episode-3\n" in output

        downloader = FakeStreamingAudioDownloader()
        import_django_chat_catalog(
            _load_with_hidden(3), copy_audio=True, audio_downloader=downloader
        )
        assert sorted(downloader.urls) == [
            "https://cdn.simplecast.test/1.mp3",
            "https://cdn.simplecast.test/2.mp3",
        ]

    # Taken offline in Wagtail: it stays offline and needs no further action.
    Episode.objects.get(episode_number=3).unpublish()
    output = _run_catalog_command(monkeypatch, _load_with_hidden(3))
    assert "still public" not in output
    assert not Episode.objects.get(episode_number=3).live


@pytest.mark.django_db
def test_import_keeps_audio_title_and_subtitle_changed_in_wagtail(tmp_path: Path) -> None:
    with override_settings(MEDIA_ROOT=tmp_path):
        import_django_chat_catalog(
            _load_with_outage(), copy_audio=True, audio_downloader=FakeStreamingAudioDownloader()
        )
        edited, moved = (
            Audio.objects.get(django_chat_import_metadata__episode_metadata__episode_number=number)
            for number in (3, 2)
        )
        assert (edited.title, edited.subtitle) == ("Catalog Episode 3", "Episode 3")
        for audio in (edited, moved):
            audio.title, audio.subtitle = "Edited title", "Edited subtitle"
            audio.save()
        # A new source file replaces the copy, not the texts.
        EpisodeAudioImportMetadata.objects.filter(audio=moved).update(source_url="https://old.test")

        result = import_django_chat_catalog(
            _load_with_outage(), copy_audio=True, audio_downloader=FakeStreamingAudioDownloader()
        ).import_result

        assert result.audio_copied == 1
        for audio in (edited, moved):
            audio.refresh_from_db()
            assert (audio.title, audio.subtitle) == ("Edited title", "Edited subtitle")


@pytest.mark.django_db
def test_malformed_link_does_not_stop_the_import() -> None:
    catalog = _load_with_outage()
    episodes = tuple(
        replace(
            episode,
            simplecast=replace(
                cast(Any, episode.simplecast),
                long_description_html='<h3>Links</h3><ul><li><a href="https://[bad].test">Bad</a>'
                '</li><li><a href="https://good.test">Good</a></li></ul>',
            ),
        )
        for episode in catalog.source_data.episodes
    )

    import_django_chat_catalog(
        replace(catalog, source_data=replace(catalog.source_data, episodes=episodes))
    )

    body = str(Episode.objects.get(episode_number=3).body)
    assert "Bad" in body
    assert "[bad]" not in body
    assert "https://good.test" in body


@pytest.mark.django_db
@pytest.mark.parametrize(
    "broken", [SITE, SIMPLECAST_DISTRIBUTION_CHANNELS_URL, SIMPLECAST_PODCAST_URL]
)
def test_failed_podcast_request_keeps_links_and_podcast_data(broken: str) -> None:
    import_django_chat_catalog(_load_with_outage())
    podcast_metadata = PodcastSourceMetadata.objects.values().get()
    links = list(PodcastSourceLink.objects.order_by("pk").values())
    assert len(links) == 2

    catalog = _load_with_outage(broken)
    result = import_django_chat_catalog(catalog).import_result

    assert len(catalog.failed_podcast_requests) == 1
    assert PodcastSourceMetadata.objects.values().get() == podcast_metadata
    assert list(PodcastSourceLink.objects.order_by("pk").values()) == links
    assert len(result.source_links) == 2


@pytest.mark.django_db
def test_complete_answer_without_links_still_removes_them() -> None:
    import_django_chat_catalog(_load_with_outage())
    catalog = _load_with_outage()

    import_django_chat_catalog(
        replace(catalog, source_data=replace(catalog.source_data, source_links=()))
    )

    assert not PodcastSourceLink.objects.exists()


@pytest.mark.django_db
def test_import_catalog_management_command_reports_simplecast_outages(monkeypatch: Any) -> None:
    broken: list[str] = []
    monkeypatch.setattr(
        "django_chat.imports.management.commands.import_django_chat_catalog."
        "load_live_catalog_source_data",
        lambda **_kwargs: _load_with_outage(*broken),
    )
    call_command("import_django_chat_catalog", stdout=StringIO())
    before = _episode_state()

    broken[:] = [SECOND_PAGE]
    for options in ([], ["--dry-run"]):
        with pytest.raises(CommandError, match="episode list could not be fetched"):
            call_command("import_django_chat_catalog", *options, stdout=StringIO())

    broken[:] = [SITE, EPISODE_DETAILS]
    for options in ([], ["--dry-run"]):
        stdout = StringIO()
        call_command("import_django_chat_catalog", *options, stdout=stdout)
        assert "Simplecast requests failed: site." in stdout.getvalue()
        assert "3 known episode(s) left unchanged" in stdout.getvalue()
    assert _episode_state() == before


@pytest.mark.django_db
def test_reimport_keeps_podcast_page_saved_in_wagtail() -> None:
    import_django_chat_catalog(_load_with_outage(SECOND_PAGE))
    podcast = cast(Any, Podcast.objects.get())
    Podcast.objects.filter(pk=podcast.pk).update(description="Changed without a revision")
    import_django_chat_catalog(_load_with_outage())
    podcast.refresh_from_db()
    assert podcast.description == "Django Chat source feed"

    edited = {
        "title": "Edited title",
        "description": "Edited description",
        "subtitle": "Edited subtitle",
        "search_description": "Edited summary",
        "author": "Edited author",
        "email": "editor@example.com",
        "keywords": "edited, keywords",
        "itunes_categories": '{"Education": []}',
        "explicit": 1,
    }
    for name, value in edited.items():
        setattr(podcast, name, value)
    podcast.next_episode_number = 2
    podcast.save_revision().publish()
    PodcastSourceMetadata.objects.update(source_title="stale")

    import_django_chat_catalog(_load_with_outage())

    podcast.refresh_from_db()
    assert {name: getattr(podcast, name) for name in edited} == edited
    assert not podcast.has_unpublished_changes
    # Numbering and source metadata still follow the import.
    assert podcast.next_episode_number == 4
    assert PodcastSourceMetadata.objects.get().source_title == "Django Chat"


@pytest.mark.django_db
def test_catalog_import_can_import_more_than_fixture_sample() -> None:
    catalog = _fake_catalog_source(extra_episode_count=2)

    result = import_django_chat_catalog(catalog)

    assert result.import_result.episodes_created == 10
    assert Episode.objects.count() == 10
    assert EpisodeSourceMetadata.objects.count() == 10
    assert EpisodeAudioImportMetadata.objects.count() == 0
    extra_metadata = EpisodeSourceMetadata.objects.get(episode_number=10_000)
    assert extra_metadata.episode.keywords == "extra keyword 10000, django"
    assert extra_metadata.episode.episode_number == 10_000
    assert extra_metadata.episode.episode_type == "full"
    assert extra_metadata.episode.season is None
    assert cast(Any, Season).objects.count() == 1
    podcast_page = cast(Any, Podcast.objects.get())
    max_episode_number = max(
        number
        for number in Episode.objects.descendant_of(podcast_page).values_list(
            "episode_number",
            flat=True,
        )
        if number is not None
    )
    assert podcast_page.automatic_episode_numbering_enabled is True
    assert podcast_page.next_episode_number == max_episode_number + 1


@pytest.mark.django_db
def test_catalog_import_backfills_episode_keywords_on_reimport() -> None:
    catalog = _fake_catalog_source(extra_episode_count=1)
    import_django_chat_catalog(catalog)
    extra_metadata = EpisodeSourceMetadata.objects.get(episode_number=10_000)
    extra_episode = extra_metadata.episode
    episode_ids = set(Episode.objects.values_list("id", flat=True))
    metadata_ids = set(EpisodeSourceMetadata.objects.values_list("id", flat=True))

    assert extra_episode.keywords == "extra keyword 10000, django"
    extra_episode.keywords = ""
    extra_episode.save(update_fields=["keywords"])

    result = import_django_chat_catalog(catalog)

    assert result.import_result.episodes_created == 0
    assert set(Episode.objects.values_list("id", flat=True)) == episode_ids
    assert set(EpisodeSourceMetadata.objects.values_list("id", flat=True)) == metadata_ids
    extra_episode.refresh_from_db()
    assert extra_episode.keywords == "extra keyword 10000, django"


def test_catalog_import_plan_mixes_simplecast_and_rss_audio_sizes() -> None:
    catalog = _fake_catalog_source(extra_episode_count=1)

    plan = build_import_plan(catalog.source_data)

    previous_simplecast_only_size = sum(
        episode.simplecast.audio_file_size or 0
        for episode in catalog.source_data.episodes
        if episode.simplecast is not None
    )
    expected_size = sum(
        cast(
            int,
            episode.simplecast.audio_file_size
            if episode.simplecast is not None and episode.simplecast.audio_file_size is not None
            else episode.rss.enclosure.length,
        )
        for episode in catalog.source_data.episodes
        if episode.rss is not None and episode.rss.enclosure is not None
    )
    assert expected_size > previous_simplecast_only_size
    assert plan.source_audio_byte_size == expected_size


@pytest.mark.django_db
def test_import_catalog_management_command_dry_run_rolls_back(
    monkeypatch: Any,
) -> None:
    catalog = _fake_catalog_source(extra_episode_count=1)

    monkeypatch.setattr(
        "django_chat.imports.management.commands.import_django_chat_catalog."
        "load_live_catalog_source_data",
        lambda **_kwargs: catalog,
    )
    stdout = StringIO()

    call_command("import_django_chat_catalog", "--dry-run", "--max-episodes=3", stdout=stdout)

    output = stdout.getvalue()
    assert "Fetched Django Chat catalog source data" in output
    assert "Dry-run catalog import rolled back" in output
    assert Episode.objects.count() == 0
    assert EpisodeSourceMetadata.objects.count() == 0


def test_import_catalog_management_command_rejects_cover_image_dry_run() -> None:
    with pytest.raises(CommandError, match="--copy-cover-image cannot be combined"):
        call_command("import_django_chat_catalog", "--dry-run", "--copy-cover-image")


def test_import_catalog_management_command_rejects_audio_dry_run() -> None:
    with pytest.raises(CommandError, match="--copy-audio cannot be combined"):
        call_command("import_django_chat_catalog", "--dry-run", "--copy-audio")


@pytest.mark.django_db
def test_catalog_streaming_audio_copy_is_idempotent(tmp_path: Path) -> None:
    catalog = _fake_catalog_source(extra_episode_count=1)
    downloader = FakeStreamingAudioDownloader()

    with override_settings(MEDIA_ROOT=tmp_path):
        first = import_django_chat_catalog(
            catalog,
            copy_audio=True,
            audio_downloader=downloader,
        )
        audio_ids = set(Audio.objects.values_list("id", flat=True))
        audio_metadata_ids = set(EpisodeAudioImportMetadata.objects.values_list("id", flat=True))
        episode_ids = set(Episode.objects.values_list("id", flat=True))
        second = import_django_chat_catalog(
            catalog,
            copy_audio=True,
            audio_downloader=FailingStreamingAudioDownloader(),
        )

    assert first.import_result.audio_created == 9
    assert first.import_result.audio_copied == 9
    assert first.import_result.audio_skipped == 0
    assert second.import_result.audio_created == 0
    assert second.import_result.audio_copied == 0
    assert second.import_result.audio_skipped == 9
    assert len(downloader.urls) == 9
    assert set(Audio.objects.values_list("id", flat=True)) == audio_ids
    assert set(EpisodeAudioImportMetadata.objects.values_list("id", flat=True)) == (
        audio_metadata_ids
    )
    assert set(Episode.objects.values_list("id", flat=True)) == episode_ids
    assert Episode.objects.count() == 9
    assert EpisodeAudioImportMetadata.objects.count() == 9
    assert all(
        storage_name.startswith("cast_audio/django-chat-catalog/")
        for storage_name in EpisodeAudioImportMetadata.objects.values_list(
            "storage_name",
            flat=True,
        )
    )


@pytest.mark.django_db
def test_import_catalog_management_command_uses_limiter_option(monkeypatch: Any) -> None:
    seen_options: dict[str, Any] = {}

    def fake_loader(**kwargs: Any) -> CatalogSourceData:
        seen_options.update(kwargs)
        return _fake_catalog_source(extra_episode_count=0)

    monkeypatch.setattr(
        "django_chat.imports.management.commands.import_django_chat_catalog."
        "load_live_catalog_source_data",
        fake_loader,
    )
    stdout = StringIO()

    call_command("import_django_chat_catalog", "--max-episodes=3", stdout=stdout)

    assert seen_options["max_episodes"] == 3
    assert "episodes_total=8" in stdout.getvalue()
    assert Episode.objects.count() == 8


class FakeCatalogJsonFetcher:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, source_url: str, _timeout: float) -> dict[str, Any]:
        self.urls.append(source_url)
        if source_url == SIMPLECAST_PODCAST_URL:
            return {
                "href": SIMPLECAST_PODCAST_URL,
                "id": "19d48b52-7d9d-4294-8dbf-7f2739ba2e91",
                "title": "Django Chat",
                "feed_url": RSS_FEED_URL,
                "site": {"href": "https://api.simplecast.com/sites/site-id", "id": "site-id"},
                "distribution_channels": {"href": SIMPLECAST_DISTRIBUTION_CHANNELS_URL},
                "episodes": {"count": 3},
            }
        if source_url == "https://api.simplecast.com/sites/site-id":
            return {
                "href": source_url,
                "id": "site-id",
                "podcast": {"id": "19d48b52-7d9d-4294-8dbf-7f2739ba2e91"},
                "menu_links": {
                    "collection": [
                        {"id": "youtube", "name": "YouTube", "url": "https://youtube.test"}
                    ]
                },
                "site_links": {"collection": []},
            }
        if source_url == SIMPLECAST_DISTRIBUTION_CHANNELS_URL:
            return {
                "collection": [
                    {
                        "id": "apple",
                        "href": "https://api.simplecast.com/distribution/apple",
                        "url": "https://podcasts.apple.test/django-chat",
                        "distribution_channel": {"id": "apple", "name": "Apple Podcasts"},
                    }
                ]
            }
        if source_url.startswith(SIMPLECAST_EPISODES_URL):
            return _episode_page_payload(
                source_url,
                episodes=[3, 2],
                next_url="https://api.simplecast.com/page-2",
            )
        if source_url == "https://api.simplecast.com/page-2":
            return _episode_page_payload(source_url, episodes=[1], next_url=None)
        if source_url.startswith("https://api.simplecast.com/episodes/"):
            number = int(source_url.rsplit("-", 1)[1])
            return _episode_payload(number, source_kind="detail")
        msg = f"Unexpected URL {source_url}"
        raise AssertionError(msg)


class ConcurrentDetailJsonFetcher(FakeCatalogJsonFetcher):
    def __init__(self, *, failing_numbers: set[int]) -> None:
        super().__init__()
        self.failing_numbers = failing_numbers
        self.barrier = threading.Barrier(3, timeout=5)

    def __call__(self, source_url: str, _timeout: float) -> dict[str, Any]:
        if source_url.startswith("https://api.simplecast.com/episodes/episode-"):
            self.barrier.wait()
            if int(source_url.rsplit("-", 1)[1]) in self.failing_numbers:
                raise OSError(source_url)
        return super().__call__(source_url, _timeout)


class OutageJsonFetcher(FakeCatalogJsonFetcher):
    """Fail the given URLs; a trailing ``*`` matches a prefix."""

    def __init__(self, *broken: str) -> None:
        super().__init__()
        self.broken = broken

    def __call__(self, source_url: str, _timeout: float) -> dict[str, Any]:
        if any(
            source_url.startswith(url[:-1]) if url.endswith("*") else source_url == url
            for url in self.broken
        ):
            raise OSError(source_url)
        return super().__call__(source_url, _timeout)


class FailingJsonFetcher:
    def __call__(self, source_url: str, _timeout: float) -> dict[str, Any]:
        raise OSError(source_url)


class FakeStreamingAudioDownloader:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, source_url: str, destination: Path) -> DownloadedAudioFile:
        self.urls.append(source_url)
        content = f"streamed fake audio for {source_url}".encode()
        destination.write_bytes(content)
        return DownloadedAudioFile(
            path=destination,
            byte_size=len(content),
            content_type="audio/mpeg",
            content_length=len(content),
            filename="catalog.mp3",
        )


class FailingStreamingAudioDownloader:
    def __call__(self, source_url: str, destination: Path) -> DownloadedAudioFile:
        msg = f"Unexpected streaming audio download: {source_url}"
        raise AssertionError(msg)


def _fake_catalog_source(*, extra_episode_count: int) -> CatalogSourceData:
    sample = load_sample_source_data()
    extra_rss = tuple(_extra_rss_episode(index) for index in range(extra_episode_count))
    rss_podcast = replace(sample.rss_podcast, episodes=(*sample.rss_podcast.episodes, *extra_rss))
    episodes = merge_episode_sources(rss_podcast.episodes, ())
    # Keep the richer sample Simplecast data for the original fixtures. The
    # catalog import creates episodes with a detail record only.
    simplecast = {
        episode.matching_key: episode.simplecast
        for episode in sample.episodes
        if episode.simplecast is not None
    }
    template = next(iter(simplecast.values()))
    merged = tuple(
        replace(
            episode,
            simplecast=replace(
                simplecast.get(episode.matching_key)
                or replace(
                    template,
                    id=f"simplecast-{episode.rss_guid}",
                    guid=episode.rss_guid,
                    slug=f"extra-{episode.episode_number}",
                    title=episode.title,
                    episode_number=episode.episode_number,
                    season_number=None,
                    audio_file_url=None,
                    audio_file_size=None,
                ),
                source_kind="detail",
            ),
        )
        for episode in episodes
    )
    source_data = ImportSourceData(
        rss_podcast=rss_podcast,
        simplecast_podcast=sample.simplecast_podcast,
        simplecast_site=sample.simplecast_site,
        source_links=sample.source_links,
        episodes=merged,
    )
    return CatalogSourceData(
        source_data=source_data,
        fetch_summary=CatalogSourceFetchSummary(
            rss_episode_count=len(rss_podcast.episodes),
            simplecast_list_episode_count=len(sample.episodes),
            simplecast_detail_episode_count=4,
            simplecast_page_count=1,
            source_link_count=len(sample.source_links),
        ),
    )


def _extra_rss_episode(index: int) -> RssEpisode:
    number = 10_000 + index
    guid = f"00000000-0000-4000-8000-{number:012d}"
    return RssEpisode(
        source_url=RSS_FEED_URL,
        guid=guid,
        guid_is_permalink=False,
        title=f"Extra Catalog Episode {number}",
        published_at=None,
        description_html=f"<p>Extra episode {number}</p>",
        content_html=f"<p>Extra episode {number} details</p>",
        author="Django Chat",
        link=f"https://djangochat.com/episodes/extra-{number}",
        duration_seconds=60,
        episode_number=number,
        episode_type="full",
        explicit=False,
        keywords=(f"extra keyword {number}", "django"),
        enclosure=RssEnclosure(
            url=f"https://media.example.com/extra-{number}.mp3",
            media_type="audio/mpeg",
            length=1234,
        ),
    )


def _rss_xml(count: int) -> str:
    items = "\n".join(_rss_item(number) for number in range(count, 0, -1))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:atom="http://www.w3.org/2005/Atom"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     version="2.0">
  <channel>
    <atom:link rel="self" href="{RSS_FEED_URL}" />
    <title>Django Chat</title>
    <description>Django Chat source feed</description>
    <link>https://djangochat.com</link>
    <itunes:author>Django Chat</itunes:author>
    <itunes:explicit>false</itunes:explicit>
    {items}
  </channel>
</rss>"""


def _rss_item(number: int) -> str:
    guid = _guid(number)
    return f"""
    <item>
      <guid isPermaLink="false">{guid}</guid>
      <title>Catalog Episode {number}</title>
      <pubDate>Wed, 15 Apr 2026 08:00:00 +0000</pubDate>
      <description><![CDATA[<p>Episode {number}</p>]]></description>
      <itunes:duration>00:01:00</itunes:duration>
      <itunes:episode>{number}</itunes:episode>
      <itunes:explicit>false</itunes:explicit>
      <enclosure url="https://media.example.com/{number}.mp3" type="audio/mpeg" length="1234" />
    </item>"""


def _episode_page_payload(
    source_url: str,
    *,
    episodes: list[int],
    next_url: str | None,
) -> dict[str, Any]:
    return {
        "href": source_url,
        "count": 3,
        "pages": {
            "current": 1,
            "limit": len(episodes),
            "total": 2,
            "next": {"href": next_url} if next_url else None,
        },
        "collection": [_episode_payload(number, source_kind="list") for number in episodes],
    }


def _episode_payload(number: int, *, source_kind: str) -> dict[str, Any]:
    payload = {
        "href": f"https://api.simplecast.com/episodes/episode-{number}",
        "id": f"episode-{number}",
        "guid": _guid(number),
        "slug": f"catalog-episode-{number}",
        "title": f"Catalog Episode {number}",
        "number": number,
        "duration": 60,
        "description": f"Episode {number} summary",
        "long_description": f"<p>Episode {number} detail from {source_kind}</p>",
        "audio_file_url": f"https://cdn.simplecast.test/{number}.mp3",
        "audio_file_size": 1234,
        "enclosure_url": f"https://podtrac.test/{number}.mp3",
        "status": "published",
        "is_explicit": False,
    }
    if source_kind == "list":
        # As in the live API, only the detail record has these fields.
        for name in ("long_description", "audio_file_url", "audio_file_size"):
            del payload[name]
    return payload


def _guid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"
