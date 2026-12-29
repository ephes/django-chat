"""Synthetic races and storage failures through both public audio-copy paths."""

from typing import Any, cast

import pytest
from cast.models import Audio
from django.core.files.base import ContentFile

from django_chat.imports import import_sample as sample
from django_chat.imports.models import EpisodeAudioImportMetadata, EpisodeSourceMetadata


@pytest.fixture
def audio_state(sample_catalog, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    metadata = sample_catalog.episode_metadata[0]
    copied = sample.copy_django_chat_sample_audio((metadata,), audio_downloader=download)[0]
    return metadata, copied, tmp_path


def download(url):
    return sample.DownloadedAudio(b"original audio", content_length=14, filename="synthetic.mp3")


def error_page(content, content_type):
    return lambda url: sample.DownloadedAudio(
        content, content_type=content_type, content_length=len(content), filename="synthetic.mp3"
    )


def copy(metadata, streaming, callback):
    if not streaming:
        return sample.copy_django_chat_sample_audio((metadata,), audio_downloader=callback)

    def stream(url, destination):
        payload = callback(url)
        destination.write_bytes(payload.content)
        return sample.DownloadedAudioFile(
            destination,
            len(payload.content),
            content_type=payload.content_type,
            content_length=payload.content_length,
            filename="synthetic.mp3",
        )

    return sample.copy_django_chat_catalog_audio((metadata,), audio_downloader=stream)


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    "change",
    ["simplecast_audio_file_url", "simplecast_episode_id", "audio_file_size", "duration_seconds"],
)
def test_source_generation_change_rejects_publication(audio_state, streaming, change):
    metadata, previous, root = audio_state
    EpisodeSourceMetadata.objects.filter(pk=metadata.pk).update(
        simplecast_audio_file_url="https://media.example.test/new.mp3"
    )
    metadata.refresh_from_db()
    old_name = previous.audio.mp3.name
    old_bytes = (root / old_name).read_bytes()
    injected = []

    def racing_download(url):
        new_value = (
            "https://media.example.test/newer.mp3"
            if change.endswith("url")
            else "new-identity"
            if change.endswith("id")
            else 999
        )
        EpisodeSourceMetadata.objects.filter(pk=metadata.pk).update(**{change: new_value})
        injected.append(change)
        return download(url)

    with pytest.raises(ValueError, match="changed.*rerun"):
        copy(metadata, streaming, racing_download)
    assert injected == [change]
    previous.audio.refresh_from_db()
    previous.audio_metadata.refresh_from_db()
    assert previous.audio.mp3.name == old_name
    assert previous.audio_metadata.storage_name == old_name
    assert (root / old_name).read_bytes() == old_bytes


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("failure", ["audio-save", "import-metadata", "attachment"])
def test_publication_failure_compensates_only_owned_files(
    audio_state, streaming, failure, monkeypatch
):
    metadata, previous, root = audio_state
    EpisodeSourceMetadata.objects.filter(pk=metadata.pk).update(
        simplecast_audio_file_url="https://media.example.test/new.mp3"
    )
    metadata.refresh_from_db()
    old_name = previous.audio.mp3.name
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    injected = []

    def fail(*args, **kwargs):
        injected.append(failure)
        raise RuntimeError("synthetic publication failure")

    if failure == "audio-save":
        monkeypatch.setattr(Audio, "save", fail)
    elif failure == "import-metadata":
        monkeypatch.setattr(EpisodeAudioImportMetadata.objects, "update_or_create", fail)
    else:
        monkeypatch.setattr(sample, "_attach_episode_audio", fail)
    with pytest.raises(RuntimeError, match="synthetic publication failure"):
        copy(metadata, streaming, download)
    assert injected == [failure]
    previous.audio.refresh_from_db()
    previous.audio_metadata.refresh_from_db()
    assert previous.audio.mp3.name == old_name
    assert previous.audio_metadata.storage_name == old_name
    assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
def test_unchanged_source_publishes_and_keeps_new_file(audio_state, streaming):
    metadata, previous, root = audio_state
    EpisodeSourceMetadata.objects.filter(pk=metadata.pk).update(
        simplecast_audio_file_url="https://media.example.test/new.mp3"
    )
    metadata.refresh_from_db()
    result = copy(metadata, streaming, download)[0]
    assert result.file_copied
    assert (root / result.audio.mp3.name).read_bytes() == b"original audio"
    assert (root / previous.audio.mp3.name).read_bytes() == b"original audio"


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
def test_file_replaced_by_an_editor_is_kept(audio_state, streaming):
    metadata, previous, _root = audio_state
    audio = previous.audio
    audio.title = "Remastered"
    audio.mp3.save("remaster.mp3", ContentFile(b"editor version"), save=False)
    audio.save(duration=False, cache_file_sizes=False)
    editor_name = audio.mp3.name

    def refuse(url):
        raise AssertionError("must not download")

    # Also when the source moved on meanwhile.
    for source_url in (metadata.simplecast_audio_file_url, "https://media.example.test/new.mp3"):
        metadata.simplecast_audio_file_url = source_url
        metadata.save()
        result = copy(metadata, streaming, refuse)[0]
        assert (result.audio_created, result.file_copied) == (False, False)
        audio.refresh_from_db()
        assert (audio.title, audio.mp3.name) == ("Remastered", editor_name)


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
def test_file_replaced_during_the_download_is_kept(audio_state, streaming):
    metadata, previous, _root = audio_state
    metadata.simplecast_audio_file_url = "https://media.example.test/new.mp3"
    metadata.save()
    audio = previous.audio

    def replace_meanwhile(url):
        audio.mp3.save("remaster.mp3", ContentFile(b"editor version"), save=False)
        audio.save(duration=False, cache_file_sizes=False)
        return download(url)

    result = copy(metadata, streaming, replace_meanwhile)[0]

    editor_name = audio.mp3.name
    audio.refresh_from_db()
    assert not result.file_copied
    assert audio.mp3.name == editor_name


@pytest.mark.django_db
def test_missing_replacement_file_is_copied_again(audio_state):
    metadata, previous, root = audio_state
    Audio.objects.filter(pk=previous.audio.pk).update(mp3="cast_audio/gone.mp3")

    result = copy(metadata, False, download)[0]

    assert result.file_copied
    assert (root / result.audio.mp3.name).read_bytes() == b"original audio"


@pytest.mark.django_db
def test_long_slug_keeps_full_unique_generation_in_storage_name(audio_state):
    from unittest.mock import patch
    from uuid import UUID

    metadata, previous, root = audio_state
    metadata.simplecast_slug = "a" * 48
    payload = download("synthetic")
    identity = UUID("12345678-1234-5678-1234-567812345678")
    with patch.object(sample, "uuid4", return_value=identity):
        for prefix in (sample.SAMPLE_AUDIO_STORAGE_PREFIX, sample.CATALOG_AUDIO_STORAGE_PREFIX):
            name = sample._destination_audio_filename(metadata, payload, storage_prefix=prefix)
            field = cast(Any, Audio)._meta.get_field("mp3")
            full_name = field.generate_filename(previous.audio, name)
            assert len(full_name) <= field.max_length
            assert identity.hex in full_name


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (b"Sorry, try again later.", "text/html"),
        (b"Sorry, try again later.", "text/plain"),
        (b'{"error": "expired"}', "application/problem+json"),
        (b"\xef\xbb\xbf\n <!DOCTYPE html><title>Not found</title>", "audio/mpeg"),
        (b'<?xml version="1.0"?><Error/>', None),
    ],
)
def test_error_page_is_not_stored_as_audio(audio_state, streaming, content, content_type):
    metadata, previous, root = audio_state
    EpisodeSourceMetadata.objects.filter(pk=metadata.pk).update(
        simplecast_audio_file_url="https://media.example.test/new.mp3"
    )
    metadata.refresh_from_db()
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    with pytest.raises(ValueError, match="not audio"):
        copy(metadata, streaming, error_page(content, content_type))

    previous.audio_metadata.refresh_from_db()
    assert previous.audio_metadata.storage_name == previous.audio.mp3.name
    assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


@pytest.mark.django_db
@pytest.mark.parametrize("streaming", [False, True])
def test_error_page_stored_by_an_earlier_import_is_fetched_again(audio_state, streaming):
    metadata, previous, root = audio_state
    EpisodeAudioImportMetadata.objects.filter(pk=previous.audio_metadata.pk).update(
        source_content_type="text/html"
    )

    result = copy(metadata, streaming, download)[0]

    assert result.file_copied
    assert (root / result.audio.mp3.name).read_bytes() == b"original audio"
    assert not copy(metadata, streaming, error_page(b"", None))[0].file_copied
