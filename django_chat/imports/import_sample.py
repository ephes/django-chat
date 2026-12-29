from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import os
import stat
import tempfile
import warnings
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlparse
from uuid import UUID, uuid4

from cast.models import Audio, Episode, ItunesArtWork, Podcast, Season
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.images import ImageFile
from django.core.files.storage import Storage
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.text import slugify
from PIL import Image as PillowImage
from PIL import UnidentifiedImageError
from wagtail.images.models import Image as WagtailImage
from wagtail.models import Page, Site

from django_chat.imports.models import (
    EpisodeAudioImportMetadata,
    EpisodeSourceMetadata,
    PodcastSourceLink,
    PodcastSourceMetadata,
)
from django_chat.imports.show_notes import (
    sanitize_show_note_html,
    structured_show_note_detail_blocks,
)
from django_chat.imports.source_data import (
    VALID_EPISODE_TYPES,
    EpisodeSourceData,
    RssPodcast,
    SimplecastEpisode,
    SimplecastPodcast,
    SimplecastSite,
    SourceLink,
    merge_episode_sources,
    parse_rss_feed,
    parse_simplecast_distribution_links,
    parse_simplecast_episode_detail,
    parse_simplecast_episode_page,
    parse_simplecast_podcast,
    parse_simplecast_site,
)
from django_chat.imports.transfer_limits import (
    AUDIO_MAX_BYTES,
    AUDIO_TRANSFER_SECONDS,
    IMAGE_MAX_BYTES,
    TEXT_MAX_BYTES,
    bounded_chunks,
    transfer_deadline,
)
from django_chat.imports.url_safety import safe_urlopen

DEFAULT_SOURCE_FIXTURE_DIR = Path(__file__).parent / "tests" / "fixtures" / "django_chat_source"

DETAIL_FIXTURE_FILENAMES = (
    "simplecast_episode_detail_0_preview.json",
    "simplecast_episode_detail_1_what-is-django.json",
    "simplecast_episode_detail_2_how-to-learn-django.json",
    "simplecast_episode_detail_200_django-tasks-jake-howard.json",
)
IMPORT_AUDIO_USERNAME = "django-chat-importer"
SAMPLE_AUDIO_STORAGE_PREFIX = "django-chat-sample"
CATALOG_AUDIO_STORAGE_PREFIX = "django-chat-catalog"
AudioDownloader = Callable[[str], "DownloadedAudio"]
StreamingAudioDownloader = Callable[[str, Path], "DownloadedAudioFile"]
ImageDownloader = Callable[[str], bytes]
ARTWORK_MAX_PIXELS = 16_000_000
ARTWORK_MAX_FRAMES = 1


@dataclass(frozen=True)
class ImportSourceData:
    rss_podcast: RssPodcast
    simplecast_podcast: SimplecastPodcast
    simplecast_site: SimplecastSite
    source_links: tuple[SourceLink, ...]
    episodes: tuple[EpisodeSourceData, ...]
    # False when a request for the podcast, its site or its distribution
    # channels failed: the podcast fields and links above are then incomplete.
    podcast_complete: bool = True


SampleSourceData = ImportSourceData


@dataclass(frozen=True)
class SampleImportResult:
    podcast: Podcast
    podcast_metadata: PodcastSourceMetadata
    source_links: tuple[PodcastSourceLink, ...]
    episodes: tuple[Episode, ...]
    episode_metadata: tuple[EpisodeSourceMetadata, ...]
    audio_metadata: tuple[EpisodeAudioImportMetadata, ...]
    podcast_created: bool
    episodes_created: int
    audio_created: int
    audio_copied: int
    audio_skipped: int
    # Slugs of known episodes left unchanged because the source returned less
    # Simplecast data than is already stored.
    episodes_kept: tuple[str, ...] = ()
    # Titles of new episodes not imported because their Simplecast detail record
    # was missing.
    episodes_skipped: tuple[str, ...] = ()
    # Titles of all episodes left out because Simplecast marks them as hidden, and
    # slugs of those that an earlier import made public here and that still are.
    episodes_hidden: tuple[str, ...] = ()
    hidden_episodes_still_live: tuple[str, ...] = ()


@dataclass(frozen=True)
class DownloadedAudio:
    content: bytes
    content_type: str | None = None
    content_length: int | None = None
    filename: str | None = None


@dataclass(frozen=True)
class DownloadedAudioFile:
    path: Path
    byte_size: int
    content_type: str | None = None
    content_length: int | None = None
    filename: str | None = None


@dataclass(frozen=True)
class AudioSourceSelection:
    url: str
    kind: str
    generation: tuple[Any, ...]


@dataclass(frozen=True)
class AudioCopyResult:
    audio_metadata: EpisodeAudioImportMetadata
    audio: Audio
    audio_created: bool
    file_copied: bool


@dataclass(frozen=True)
class ImportPlan:
    rss_episode_count: int
    simplecast_episode_count: int
    merged_episode_count: int
    source_link_count: int
    source_audio_byte_size: int | None
    episodes_kept: tuple[str, ...] = ()
    episodes_skipped: tuple[str, ...] = ()
    episodes_hidden: tuple[str, ...] = ()
    hidden_episodes_still_live: tuple[str, ...] = ()


def load_sample_source_data(
    fixture_dir: Path | str = DEFAULT_SOURCE_FIXTURE_DIR,
) -> SampleSourceData:
    fixture_path = Path(fixture_dir)
    rss_podcast = parse_rss_feed(_read_text(fixture_path, "rss_feed.xml"))
    simplecast_podcast = parse_simplecast_podcast(
        _read_json(fixture_path, "simplecast_podcast.json")
    )
    simplecast_site = parse_simplecast_site(_read_json(fixture_path, "simplecast_site.json"))
    distribution_links = parse_simplecast_distribution_links(
        _read_json(fixture_path, "simplecast_distribution_channels.json")
    )
    simplecast_episodes = (
        *_load_simplecast_detail_episodes(fixture_path),
        *parse_simplecast_episode_page(
            _read_json(fixture_path, "simplecast_episode_list_latest.json")
        ).episodes,
        *parse_simplecast_episode_page(
            _read_json(fixture_path, "simplecast_episode_list_oldest.json")
        ).episodes,
    )

    return SampleSourceData(
        rss_podcast=rss_podcast,
        simplecast_podcast=simplecast_podcast,
        simplecast_site=simplecast_site,
        source_links=(
            *simplecast_site.menu_links,
            *simplecast_site.social_links,
            *distribution_links,
        ),
        episodes=merge_episode_sources(rss_podcast.episodes, simplecast_episodes),
    )


def import_django_chat_sample(
    fixture_dir: Path | str = DEFAULT_SOURCE_FIXTURE_DIR,
    *,
    copy_audio: bool = False,
    audio_downloader: AudioDownloader | None = None,
    cover_image_downloader: ImageDownloader | None = None,
) -> SampleImportResult:
    source_data = load_sample_source_data(fixture_dir)
    return import_django_chat_source_data(
        source_data,
        copy_audio=copy_audio,
        audio_downloader=audio_downloader,
        cover_image_downloader=cover_image_downloader,
    )


def import_django_chat_source_data(
    source_data: ImportSourceData,
    *,
    copy_audio: bool = False,
    audio_downloader: AudioDownloader | None = None,
    cover_image_downloader: ImageDownloader | None = None,
    skip_incomplete_new_episodes: bool = False,
) -> SampleImportResult:
    # Fetch before reserving the tree owner. Concurrent first imports may both
    # download, but only the owner that still needs a cover persists its bytes.
    image_url = source_data.simplecast_podcast.image_url or source_data.rss_podcast.image_url or ""
    cover_bytes = None
    if cover_image_downloader is not None and image_url:
        has_cover = PodcastSourceMetadata.objects.filter(
            simplecast_podcast_id=source_data.simplecast_podcast.id,
            podcast__cover_image__isnull=False,
            podcast__itunes_artwork__isnull=False,
        ).exists()
        if not has_cover:
            # A hand-created podcast can be adopted by slug before it has
            # source metadata. Preserve its editor-owned cover as well.
            has_cover = (
                Podcast.objects.child_of(_get_podcast_parent_page())
                .filter(
                    slug=settings.DJANGO_CHAT_PODCAST_SLUG,
                    cover_image__isnull=False,
                    itunes_artwork__isnull=False,
                )
                .exists()
            )
        if not has_cover:
            cover_bytes = cover_image_downloader(image_url)
            if cover_bytes:
                _validate_artwork(cover_bytes)
    with _catalog_artwork_boundary(cover_image_downloader is not None) as artwork_objects:
        parent_page = _get_podcast_parent_page()
        # Lock a stable, already existing row BEFORE any catalog absence check.
        # Re-read after acquiring it: an earlier owner may have changed tree
        # paths/numchild while we waited. PostgreSQL holds this to outer commit.
        parent_page = Page.objects.select_for_update().get(pk=parent_page.pk).specific
        podcast, podcast_created = _get_or_create_podcast_page(
            parent_page,
            source_data.rss_podcast,
            source_data.simplecast_podcast,
        )
        podcast_metadata = PodcastSourceMetadata.objects.filter(
            simplecast_podcast_id=source_data.simplecast_podcast.id
        ).first()
        if podcast_metadata is None or source_data.podcast_complete:
            _update_podcast_page(podcast, source_data.rss_podcast, source_data.simplecast_podcast)
            podcast_metadata = _update_podcast_metadata(
                podcast,
                source_data.rss_podcast,
                source_data.simplecast_podcast,
                source_data.simplecast_site,
            )
            source_links = _update_podcast_source_links(podcast_metadata, source_data.source_links)
        else:
            # A failed request is not an empty answer: keep what is stored.
            source_links = tuple(cast(Any, podcast_metadata).source_links.all())
        if cover_image_downloader is not None:
            _ensure_podcast_cover_image(
                podcast,
                str(podcast_metadata.image_url or ""),
                cover_bytes,
                artwork_objects,
            )

        episodes: list[Episode] = []
        episode_metadata: list[EpisodeSourceMetadata] = []
        episodes_kept: list[str] = []
        episodes_skipped: list[str] = []
        episodes_hidden: list[str] = []
        hidden_episodes_still_live: list[str] = []
        episodes_created = 0
        for episode_source in source_data.episodes:
            existing_metadata = _known_episode_metadata(podcast, episode_source)
            if episode_source.simplecast is not None and episode_source.simplecast.is_hidden:
                # A page imported earlier stays as it is: whether it goes offline
                # is an editor's decision, so the import only names it.
                episodes_hidden.append(episode_source.title)
                if existing_metadata is not None:
                    page = cast(Any, existing_metadata.episode)
                    if page.live:
                        hidden_episodes_still_live.append(str(page.slug))
                continue
            if (
                skip_incomplete_new_episodes
                and existing_metadata is None
                and not _has_simplecast_detail(episode_source)
            ):
                # Without the detail record the page would go live under a
                # provisional slug or without show notes. The next run adds it.
                episodes_skipped.append(episode_source.title)
                continue
            episode = (
                cast(Episode, existing_metadata.episode)
                if existing_metadata is not None
                else _create_episode_page(podcast, episode_source)
            )
            episodes.append(episode)
            if existing_metadata is not None and _source_lost_simplecast_data(
                existing_metadata, episode_source
            ):
                episodes_kept.append(str(cast(Any, episode).slug))
                episode_metadata.append(existing_metadata)
                continue
            _update_episode_page(episode, episode_source, podcast=podcast)
            episode_metadata.append(
                _update_episode_metadata(episode, episode_source, existing_metadata)
            )
            if existing_metadata is None:
                episodes_created += 1
        _update_podcast_automatic_numbering(podcast)

    audio_results = (
        copy_django_chat_sample_audio(tuple(episode_metadata), audio_downloader=audio_downloader)
        if copy_audio
        else ()
    )

    audio_skipped = len(audio_results) - sum(1 for result in audio_results if result.file_copied)
    return SampleImportResult(
        podcast=podcast,
        podcast_metadata=podcast_metadata,
        source_links=source_links,
        episodes=tuple(episodes),
        episode_metadata=tuple(episode_metadata),
        audio_metadata=tuple(result.audio_metadata for result in audio_results),
        podcast_created=podcast_created,
        episodes_created=episodes_created,
        audio_created=sum(1 for result in audio_results if result.audio_created),
        audio_copied=sum(1 for result in audio_results if result.file_copied),
        audio_skipped=audio_skipped,
        episodes_kept=tuple(episodes_kept),
        episodes_skipped=tuple(episodes_skipped),
        episodes_hidden=tuple(episodes_hidden),
        hidden_episodes_still_live=tuple(hidden_episodes_still_live),
    )


def hidden_episode_warnings(result: SampleImportResult | ImportPlan) -> list[str]:
    """Lines naming the episodes an import left out because Simplecast hides them."""
    lines: list[str] = []
    if result.episodes_hidden:
        lines.append(
            f"{len(result.episodes_hidden)} episode(s) hidden in Simplecast skipped: "
            f"{', '.join(result.episodes_hidden)}"
        )
    if result.hidden_episodes_still_live:
        lines.append(
            f"{len(result.hidden_episodes_still_live)} of them imported earlier and still public "
            "on this site; unpublish them in Wagtail to hide them here: "
            f"{', '.join(result.hidden_episodes_still_live)}"
        )
    return lines


def copy_django_chat_sample_audio(
    episode_metadata: tuple[EpisodeSourceMetadata, ...],
    *,
    audio_downloader: AudioDownloader | None = None,
) -> tuple[AudioCopyResult, ...]:
    """Copy fixture-sample audio for source metadata rows that expose source URLs."""

    downloader = audio_downloader or default_download_audio
    results: list[AudioCopyResult] = []
    for metadata in episode_metadata:
        results.append(_copy_episode_audio(metadata, downloader))
    return tuple(results)


def copy_django_chat_catalog_audio(
    episode_metadata: tuple[EpisodeSourceMetadata, ...],
    *,
    audio_downloader: StreamingAudioDownloader | None = None,
) -> tuple[AudioCopyResult, ...]:
    """Stream-copy catalog audio without materializing full files in memory."""

    downloader = audio_downloader or default_stream_download_audio
    results: list[AudioCopyResult] = []
    for metadata in episode_metadata:
        results.append(_copy_episode_audio_streaming(metadata, downloader))
    return tuple(results)


def default_download_audio(source_url: str) -> DownloadedAudio:
    deadline = transfer_deadline(AUDIO_TRANSFER_SECONDS)
    with safe_urlopen(
        source_url, timeout=60, headers={"User-Agent": "django-chat-sample-import/1.0"}
    ) as response:
        content = b"".join(
            bounded_chunks(response, max_bytes=AUDIO_MAX_BYTES, deadline=deadline, timeout=60)
        )
        headers = response.headers
        content_type = _response_content_type(headers)
        content_length = _optional_positive_int(headers.get("Content-Length"))

    return DownloadedAudio(
        content=content,
        content_type=content_type,
        content_length=content_length,
        filename=_source_url_filename(source_url),
    )


def default_stream_download_audio(
    source_url: str,
    destination: Path,
    *,
    timeout: float = 60.0,
    chunk_size: int = 1024 * 1024,
) -> DownloadedAudioFile:
    deadline = transfer_deadline(AUDIO_TRANSFER_SECONDS)
    byte_size = 0
    # Exclusive creation: cleanup may only unlink output owned by this call.
    with destination.open("xb") as output:
        try:
            with safe_urlopen(
                source_url,
                timeout=timeout,
                headers={"User-Agent": "django-chat-catalog-import/1.0"},
            ) as response:
                for chunk in bounded_chunks(
                    response,
                    max_bytes=AUDIO_MAX_BYTES,
                    deadline=deadline,
                    timeout=timeout,
                    chunk_size=chunk_size,
                ):
                    output.write(chunk)
                    byte_size += len(chunk)
                headers = response.headers
                content_type = _response_content_type(headers)
                content_length = _optional_positive_int(headers.get("Content-Length"))
        except BaseException:
            output.close()
            destination.unlink(missing_ok=True)
            raise

    return DownloadedAudioFile(
        path=destination,
        byte_size=byte_size,
        content_type=content_type,
        content_length=content_length,
        filename=_source_url_filename(source_url),
    )


def default_download_image(source_url: str) -> bytes:
    deadline = transfer_deadline(60)
    with safe_urlopen(
        source_url, timeout=60, headers={"User-Agent": "django-chat-sample-import/1.0"}
    ) as response:
        return b"".join(
            bounded_chunks(response, max_bytes=IMAGE_MAX_BYTES, deadline=deadline, timeout=60)
        )


@contextmanager
def _catalog_artwork_boundary(with_artwork: bool) -> Generator[list[tuple[Storage, str]]]:
    if (
        with_artwork
        and not transaction.get_autocommit()
        and not transaction.get_connection().in_atomic_block
    ):
        raise RuntimeError(
            "Artwork imports require an outermost durable transaction in autocommit mode."
        )
    owned: list[tuple[Storage, str]] = []
    committed = False

    def confirm_commit() -> None:
        nonlocal committed
        committed = True

    try:
        # Django has no rollback callback. Require the actual outer commit when
        # storage is involved, so a caller cannot roll back after we return.
        with transaction.atomic(durable=with_artwork):
            if with_artwork:
                # Register first: later application callbacks may themselves
                # raise after a successful commit. Keep referenced files then.
                transaction.on_commit(confirm_commit)
            yield owned
            if owned and transaction.get_rollback():
                raise RuntimeError("Catalog artwork transaction was marked for rollback.")
    except BaseException as exc:
        if committed:
            exc.add_note("Catalog committed; its artwork was retained.")
            raise
        for storage, name in owned:
            try:
                storage.delete(name)
            except Exception:
                exc.add_note("Artwork rollback cleanup failed; storage repair is required.")
        raise


def _validate_artwork(content: bytes) -> None:
    if len(content) > IMAGE_MAX_BYTES:
        raise ValueError("Artwork exceeded its byte budget.")
    try:
        with warnings.catch_warnings(), io.BytesIO(content) as source:
            warnings.simplefilter("error", PillowImage.DecompressionBombWarning)
            with PillowImage.open(source) as image:
                width, height = image.size
                if width <= 0 or height <= 0 or width * height > ARTWORK_MAX_PIXELS:
                    raise ValueError("Artwork exceeded its pixel budget.")
                # n_frames can scan an entire animation. Seek only as far as
                # the first forbidden frame, bounding frame-discovery work.
                try:
                    image.seek(ARTWORK_MAX_FRAMES)
                except EOFError:
                    pass
                else:
                    raise ValueError("Artwork must contain a single frame.")
                image.seek(0)
                image.verify()
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        PillowImage.DecompressionBombError,
        PillowImage.DecompressionBombWarning,
    ) as exc:
        raise ValueError("Artwork is not a supported valid image.") from exc


def _ensure_podcast_cover_image(
    podcast: Podcast,
    image_url: str,
    image_bytes: bytes | None,
    owned: list[tuple[Storage, str]],
) -> None:
    """Attach the show artwork to the Podcast page where it is still missing.

    ``cover_image`` is the page's Wagtail image; the podcast feed publishes
    only ``itunes_artwork``. Whichever is already set stays as it is.
    """
    podcast_page = cast(Any, podcast)
    if not image_url or not image_bytes:
        return
    _lock_current_page(podcast)
    suffix = Path(_source_url_filename(image_url) or "show-artwork.jpg").suffix
    filename = f"{uuid4().hex}{suffix}"
    attached: dict[str, int] = {}
    if podcast_page.cover_image_id is None:
        # ImageFile (vs ContentFile) lets Wagtail's pre-save hook populate
        # width/height from the bytes. ContentFile leaves those fields NULL
        # and the save fails the NOT NULL constraint on wagtailimages_image.
        with ImageFile(io.BytesIO(image_bytes), name=filename) as image_file:
            image = WagtailImage(title=f"{podcast.title} show artwork", file=image_file)
            _save_new_artwork_file(image, "file", filename, image_file, owned)
        image.save()
        podcast_page.cover_image = image
        attached["cover_image"] = image.pk
    if podcast_page.itunes_artwork_id is None:
        with ImageFile(io.BytesIO(image_bytes), name=filename) as image_file:
            artwork = cast(Any, ItunesArtWork())
            _save_new_artwork_file(artwork, "original", filename, image_file, owned)
        try:
            artwork.save()
        finally:
            # save() also stores the square JPEG for the feed.
            if artwork.feed_image:
                owned.append((artwork.feed_image.storage, artwork.feed_image.name))
        podcast_page.itunes_artwork = artwork
        attached["itunes_artwork"] = artwork.pk
    if not attached:
        return
    podcast.save()
    # Publishing the latest revision (an open draft, for example) would remove
    # the images again. Images chosen in that revision stay.
    revision = podcast_page.latest_revision
    if revision is None:
        return
    missing = {name: pk for name, pk in attached.items() if not revision.content.get(name)}
    if missing:
        revision.content.update(missing)
        revision.save(update_fields=["content"])


def _save_new_artwork_file(
    instance: Any,
    field_name: str,
    filename: str,
    image_file: ImageFile,
    owned: list[tuple[Storage, str]],
) -> None:
    """Store the bytes under a fresh key, never a source-controlled or shared one."""
    stored = getattr(instance, field_name)
    candidate = instance._meta.get_field(field_name).generate_filename(instance, filename)
    if stored.storage.exists(candidate):
        raise ValueError("Artwork storage key already exists.")
    stored.save(filename, image_file, save=False)
    owned.append((stored.storage, stored.name))


def _load_simplecast_detail_episodes(fixture_path: Path) -> tuple[SimplecastEpisode, ...]:
    return tuple(
        parse_simplecast_episode_detail(_read_json(fixture_path, filename))
        for filename in DETAIL_FIXTURE_FILENAMES
    )


def _get_podcast_parent_page() -> Page:
    default_site = Site.objects.select_related("root_page").filter(is_default_site=True).first()
    if default_site is not None:
        return default_site.root_page.specific

    root_page = Page.get_first_root_node()
    if root_page is None:
        msg = "Wagtail does not have a root page. Run migrations before importing."
        raise RuntimeError(msg)
    return root_page.specific


def _get_or_create_podcast_page(
    parent_page: Page,
    rss_podcast: RssPodcast,
    simplecast_podcast: SimplecastPodcast,
) -> tuple[Podcast, bool]:
    metadata = (
        PodcastSourceMetadata.objects.select_related("podcast")
        .filter(simplecast_podcast_id=simplecast_podcast.id)
        .first()
    )
    if metadata is not None:
        return cast(Podcast, metadata.podcast), False

    existing = (
        Podcast.objects.child_of(parent_page).filter(slug=settings.DJANGO_CHAT_PODCAST_SLUG).first()
    )
    if existing is not None:
        return existing, False

    podcast = Podcast(
        title=simplecast_podcast.title or rss_podcast.title,
        slug=settings.DJANGO_CHAT_PODCAST_SLUG,
    )
    _update_podcast_page_fields(podcast, rss_podcast, simplecast_podcast)
    cast(Any, podcast).comments_enabled = False
    parent_page.add_child(instance=podcast)
    return podcast, True


def _lock_current_page(page: Page) -> None:
    """Hold the page row until commit and load what an editor saved meanwhile.

    Lock the row that Wagtail's own saves write first; locking the whole join
    would start with the child tables and could deadlock with an editor.
    """
    Page.objects.select_for_update().get(pk=page.pk)
    page.refresh_from_db()


def _update_podcast_page(
    podcast: Podcast,
    rss_podcast: RssPodcast,
    simplecast_podcast: SimplecastPodcast,
) -> None:
    # Same rule as _update_episode_page: a saved revision makes the page
    # editor-owned.
    if cast(Any, podcast).latest_revision_id is None:
        _lock_current_page(podcast)
    if cast(Any, podcast).latest_revision_id is not None:
        return
    _update_podcast_page_fields(podcast, rss_podcast, simplecast_podcast)
    podcast.save()


def _update_podcast_page_fields(
    podcast: Podcast,
    rss_podcast: RssPodcast,
    simplecast_podcast: SimplecastPodcast,
) -> None:
    description = simplecast_podcast.description or rss_podcast.description or ""
    title = simplecast_podcast.title or rss_podcast.title
    page = cast(Any, podcast)
    page.title = title
    page.draft_title = title
    page.slug = settings.DJANGO_CHAT_PODCAST_SLUG
    if page.owner_id is None:
        page.owner = _get_import_user()
    page.author = _join_text(simplecast_podcast.author_names) or rss_podcast.author
    page.email = rss_podcast.owner_email
    page.subtitle = _truncate(strip_tags(description), 255)
    page.description = description
    page.search_description = strip_tags(description)
    page.template_base_dir = "django_chat"
    page.itunes_categories = json.dumps(
        {category: [] for category in rss_podcast.categories},
        sort_keys=True,
    )
    page.keywords = _truncate(_join_text(rss_podcast.keywords), 255)
    page.explicit = _explicit_choice(
        simplecast_podcast.is_explicit
        if simplecast_podcast.is_explicit is not None
        else rss_podcast.explicit
    )


def _update_podcast_automatic_numbering(podcast: Podcast) -> None:
    changes = _automatic_numbering_changes(podcast)
    if changes:
        # The podcast was read before the episodes; an editor may have set
        # another number since then.
        _lock_current_page(podcast)
        changes = _automatic_numbering_changes(podcast)
    if changes:
        for field_name, value in changes.items():
            setattr(podcast, field_name, value)
        podcast.save(update_fields=list(changes))


def _automatic_numbering_changes(podcast: Podcast) -> dict[str, Any]:
    max_episode_number = (
        Episode.objects.descendant_of(podcast).aggregate(max_episode_number=Max("episode_number"))[
            "max_episode_number"
        ]
        or 0
    )
    page = cast(Any, podcast)
    next_episode_number = max(page.next_episode_number, max_episode_number + 1)
    changes: dict[str, Any] = {}
    if not page.automatic_episode_numbering_enabled and page.next_episode_number == 1:
        changes["automatic_episode_numbering_enabled"] = True
    if page.next_episode_number != next_episode_number:
        changes["next_episode_number"] = next_episode_number
    return changes


def _update_podcast_metadata(
    podcast: Podcast,
    rss_podcast: RssPodcast,
    simplecast_podcast: SimplecastPodcast,
    simplecast_site: SimplecastSite,
) -> PodcastSourceMetadata:
    metadata, _ = PodcastSourceMetadata.objects.update_or_create(
        simplecast_podcast_id=simplecast_podcast.id,
        defaults={
            "podcast": podcast,
            "rss_feed_url": rss_podcast.feed_url or rss_podcast.source_url,
            "simplecast_source_url": simplecast_podcast.source_url,
            "site_source_url": simplecast_site.source_url,
            "website_url": simplecast_podcast.website_url or rss_podcast.website_url or "",
            "image_url": simplecast_podcast.image_url or rss_podcast.image_url or "",
            "source_title": simplecast_podcast.title or rss_podcast.title,
            "source_description": simplecast_podcast.description or rss_podcast.description or "",
            "source_is_explicit": simplecast_podcast.is_explicit
            if simplecast_podcast.is_explicit is not None
            else rss_podcast.explicit,
            "source_episode_count": simplecast_podcast.episode_count,
            "source_published_at": simplecast_podcast.published_at or rss_podcast.published_at,
            "source_updated_at": simplecast_podcast.updated_at or rss_podcast.last_build_at,
        },
    )
    return metadata


def _update_podcast_source_links(
    podcast_metadata: PodcastSourceMetadata,
    source_links: tuple[SourceLink, ...],
) -> tuple[PodcastSourceLink, ...]:
    imported_links: list[PodcastSourceLink] = []
    source_keys: list[str] = []
    for index, source_link in enumerate(source_links):
        source_key = _source_link_key(source_link)
        source_keys.append(source_key)
        link, _ = PodcastSourceLink.objects.update_or_create(
            podcast_metadata=podcast_metadata,
            source_key=source_key,
            defaults={
                "source": source_link.source,
                "location": source_link.location,
                "source_id": source_link.source_id or "",
                "source_url": source_link.source_url or "",
                "name": source_link.name,
                "url": source_link.url,
                "display_order": (
                    source_link.order if source_link.order is not None else index * 100
                ),
                "new_window": source_link.new_window,
                "is_visible": source_link.is_visible is not False,
                "channel_id": source_link.channel_id or "",
                "channel_name": source_link.channel_name or "",
            },
        )
        imported_links.append(link)

    cast(Any, podcast_metadata).source_links.exclude(source_key__in=source_keys).delete()
    return tuple(imported_links)


def _source_link_key(source_link: SourceLink) -> str:
    if source_link.source_id:
        identifier = source_link.source_id
    elif source_link.channel_id:
        identifier = source_link.channel_id
    else:
        identifier = hashlib.sha256(f"{source_link.name}\0{source_link.url}".encode()).hexdigest()
    return f"{source_link.source}:{source_link.location}:{identifier}"


def _known_episode_metadata(
    podcast: Podcast,
    episode_source: EpisodeSourceData,
) -> EpisodeSourceMetadata | None:
    """Return the one metadata row the episode's identifiers agree on, if any."""
    identities = {
        "matching_key": episode_source.matching_key,
        "rss_guid": episode_source.rss_guid,
        "simplecast_episode_id": episode_source.simplecast_episode_id,
    }
    matches: dict[int, EpisodeSourceMetadata] = {}
    for field, value in identities.items():
        if value:
            for metadata in EpisodeSourceMetadata.objects.select_related("episode").filter(
                **{field: value}
            ):
                matches[metadata.pk] = metadata
    # The slug is a weak identifier, but the table stores it uniquely across
    # podcasts. Collect a match anywhere so a row of another podcast refuses
    # below instead of being rebound or failing later on the constraint.
    if episode_source.slug:
        for metadata in EpisodeSourceMetadata.objects.select_related("episode").filter(
            simplecast_slug=episode_source.slug
        ):
            matches[metadata.pk] = metadata
    if len(matches) > 1:
        raise ValueError("Episode identity conflict: identifiers resolve to different pages.")
    if not matches:
        return None
    metadata = next(iter(matches.values()))
    if cast(Episode, metadata.episode).get_parent().pk != podcast.pk or any(
        incoming and getattr(metadata, field) and incoming != getattr(metadata, field)
        for field, incoming in identities.items()
        if field != "matching_key"
    ):
        raise ValueError("Episode identity conflict: stored source identifiers disagree.")
    return metadata


def _create_episode_page(podcast: Podcast, episode_source: EpisodeSourceData) -> Episode:
    slug = _episode_slug(episode_source)
    existing = Episode.objects.child_of(podcast).filter(slug=slug).first()
    if existing is not None:
        msg = (
            "Episode slug collision without matching Django Chat source metadata: "
            f"slug={slug!r}, existing_title={existing.title!r}, "
            f"source_title={episode_source.title!r}. Refusing to adopt an ambiguous page."
        )
        raise RuntimeError(msg)

    episode = Episode(title=episode_source.title, slug=slug)
    _update_episode_page_fields(episode, episode_source, podcast=podcast)
    podcast.add_child(instance=episode)
    return episode


def _has_simplecast_detail(episode_source: EpisodeSourceData) -> bool:
    simplecast = episode_source.simplecast
    return simplecast is not None and simplecast.source_kind == "detail"


def _source_lost_simplecast_data(
    metadata: EpisodeSourceMetadata,
    episode_source: EpisodeSourceData,
) -> bool:
    """True when a failed or truncated Simplecast fetch would erase stored data.

    Slug, show notes and the direct audio URL come from Simplecast; the fields
    checked last only from the detail record. Falling back to RSS or the list
    copy would move a known page and copy its audio again.
    """
    simplecast = episode_source.simplecast
    if simplecast is None:
        return bool(metadata.simplecast_episode_id)
    return simplecast.source_kind != "detail" and bool(
        metadata.simplecast_audio_file_url
        or metadata.audio_file_size
        or metadata.simplecast_long_description_html
        or metadata.simplecast_transcript_html
    )


def _update_episode_page(
    episode: Episode,
    episode_source: EpisodeSourceData,
    *,
    podcast: Podcast,
) -> None:
    # A page with a Wagtail revision has been saved by an editor: it is
    # editor-owned from then on. Re-imports refresh only the source metadata
    # rows and leave the page (title, slug, body, explicit, block, ...) alone;
    # writing the live row here would also diverge from the editor's latest
    # revision. Pages never edited in Wagtail keep following the source.
    if cast(Any, episode).latest_revision_id is None:
        _lock_current_page(episode)
    if cast(Any, episode).latest_revision_id is not None:
        return
    _update_episode_page_fields(episode, episode_source, podcast=podcast)
    episode.save()


def _update_episode_page_fields(
    episode: Episode,
    episode_source: EpisodeSourceData,
    *,
    podcast: Podcast,
) -> None:
    summary = _episode_summary(episode_source)
    page = cast(Any, episode)
    page.title = episode_source.title
    page.draft_title = episode_source.title
    page.slug = _episode_slug(episode_source)
    if source_uuid := _episode_uuid(episode_source):
        page.uuid = source_uuid
    if page.owner_id is None:
        page.owner = _get_import_user()
    page.visible_date = episode_source.published_at or timezone.now()
    page.body = _episode_body(episode_source)
    page.search_description = _plain_text(summary)
    page.keywords = _truncate(
        _join_text(episode_source.rss.keywords if episode_source.rss else ()),
        255,
    )
    page.episode_number = _episode_publishing_number(episode_source)
    page.episode_type = _episode_publishing_type(episode_source)
    page.season = _episode_publishing_season(podcast, episode_source)
    page.explicit = _episode_explicit_choice(episode_source)


def _update_episode_metadata(
    episode: Episode,
    episode_source: EpisodeSourceData,
    existing: EpisodeSourceMetadata | None,
) -> EpisodeSourceMetadata:
    # Update only the row _known_episode_metadata resolved and checked.
    # A second lookup here could pick another podcast's row by a weak
    # identifier and rebind it after the conflict check passed.
    metadata_fields = _episode_metadata_fields(episode, episode_source)
    if existing is None:
        return EpisodeSourceMetadata.objects.create(**metadata_fields)

    for field_name, value in metadata_fields.items():
        setattr(existing, field_name, value)
    existing.save()
    return existing


def _copy_episode_audio(
    metadata: EpisodeSourceMetadata,
    audio_downloader: AudioDownloader,
) -> AudioCopyResult:
    source = _select_audio_source(metadata)
    existing = _existing_audio_metadata(metadata)
    if existing is not None and _editor_replaced_audio_file(existing):
        return AudioCopyResult(
            audio_metadata=existing,
            audio=cast(Audio, existing.audio),
            audio_created=False,
            file_copied=False,
        )
    if existing is not None and _existing_audio_matches_source(existing, source):
        existing_audio = cast(Audio, existing.audio)
        _update_audio_record(existing_audio, metadata, source)
        _attach_episode_audio(metadata, existing_audio)
        return AudioCopyResult(
            audio_metadata=existing,
            audio=existing_audio,
            audio_created=False,
            file_copied=False,
        )

    downloaded = audio_downloader(source.url)
    _validate_audio_size(metadata, len(downloaded.content), downloaded.content_length)
    _reject_text_response(downloaded.content_type, downloaded.content[:1024])

    return _save_downloaded_episode_audio(
        metadata,
        source,
        downloaded=downloaded,
        storage_prefix=SAMPLE_AUDIO_STORAGE_PREFIX,
    )


def _copy_episode_audio_streaming(
    metadata: EpisodeSourceMetadata,
    audio_downloader: StreamingAudioDownloader,
) -> AudioCopyResult:
    source = _select_audio_source(metadata)
    existing = _existing_audio_metadata(metadata)
    if existing is not None and _editor_replaced_audio_file(existing):
        return AudioCopyResult(
            audio_metadata=existing,
            audio=cast(Audio, existing.audio),
            audio_created=False,
            file_copied=False,
        )
    if existing is not None and _existing_audio_matches_source(existing, source):
        existing_audio = cast(Audio, existing.audio)
        _update_audio_record(existing_audio, metadata, source)
        _attach_episode_audio(metadata, existing_audio)
        return AudioCopyResult(
            audio_metadata=existing,
            audio=existing_audio,
            audio_created=False,
            file_copied=False,
        )

    with tempfile.TemporaryDirectory(prefix="django-chat-audio-") as temp_dir:
        temp_path = Path(temp_dir) / "source-audio"
        downloaded = audio_downloader(source.url, temp_path)
        _validate_audio_size(metadata, downloaded.path.stat().st_size, downloaded.content_length)
        if downloaded.byte_size != downloaded.path.stat().st_size:
            raise ValueError("Downloaded audio size metadata does not match the file.")
        with downloaded.path.open("rb") as audio_file:
            _reject_text_response(downloaded.content_type, audio_file.read(1024))

        return _save_downloaded_episode_audio(
            metadata,
            source,
            downloaded_file=downloaded,
            storage_prefix=CATALOG_AUDIO_STORAGE_PREFIX,
        )


def _validate_audio_size(
    metadata: EpisodeSourceMetadata, actual: int, declared: int | None
) -> None:
    expected = declared if declared is not None else _metadata_audio_file_size(metadata)
    if actual <= 0 or actual > AUDIO_MAX_BYTES:
        raise ValueError("Audio source returned empty or oversized content.")
    if expected is not None and actual != expected:
        raise ValueError("Audio source length does not match the expected byte size.")


def _response_content_type(headers: Any) -> str | None:
    # Without a usable header get_content_type() answers "text/plain", which
    # would make an audio file look like an error page.
    if "/" not in (headers.get("Content-Type") or ""):
        return None
    return headers.get_content_type()


def _reject_text_response(content_type: str | None, head: bytes) -> None:
    """Refuse an error page that a server sent with HTTP 200 instead of the audio."""
    if _is_text_content_type(content_type or "") or head.removeprefix(
        b"\xef\xbb\xbf"
    ).lstrip().startswith((b"<", b"{")):
        raise ValueError("Audio source returned a text response, not audio.")


def _is_text_content_type(content_type: str) -> bool:
    main_type, _, subtype = content_type.lower().partition("/")
    return main_type == "text" or subtype.endswith(("html", "json", "xml"))


def _save_downloaded_episode_audio(
    metadata: EpisodeSourceMetadata,
    source: AudioSourceSelection,
    *,
    downloaded: DownloadedAudio | None = None,
    downloaded_file: DownloadedAudioFile | None = None,
    storage_prefix: str,
) -> AudioCopyResult:
    owned_files: list[tuple[Any, str]] = []
    try:
        with transaction.atomic():
            metadata = (
                EpisodeSourceMetadata.objects.select_related("episode")
                .select_for_update()
                .get(pk=metadata.pk)
            )
            if _select_audio_source(metadata) != source:
                raise ValueError("Audio source changed during download; rerun the import.")
            existing = _existing_audio_metadata(metadata)
            if existing is not None and _editor_replaced_audio_file(existing):
                # Replaced while the source file was downloading.
                return AudioCopyResult(
                    audio_metadata=existing,
                    audio=cast(Audio, existing.audio),
                    audio_created=False,
                    file_copied=False,
                )
            audio = (
                cast(Audio, existing.audio)
                if existing is not None
                else Audio(user=_get_import_user())
            )
            audio_created = audio.pk is None
            _update_audio_record(
                audio,
                metadata,
                source,
                downloaded=downloaded,
                downloaded_file=downloaded_file,
                storage_prefix=storage_prefix,
                owned_files=owned_files,
            )
            audio_import_metadata, _ = EpisodeAudioImportMetadata.objects.update_or_create(
                episode_metadata=metadata,
                defaults={
                    "audio": audio,
                    "source_url": source.url,
                    "source_url_kind": source.kind,
                    "source_content_type": _downloaded_audio_content_type(
                        downloaded=downloaded,
                        downloaded_file=downloaded_file,
                    ),
                    "source_byte_size": _downloaded_source_byte_size(
                        metadata,
                        downloaded=downloaded,
                        downloaded_file=downloaded_file,
                    ),
                    "copied_byte_size": _downloaded_copied_byte_size(
                        downloaded=downloaded,
                        downloaded_file=downloaded_file,
                    ),
                    "storage_name": cast(Any, audio).mp3.name,
                    "copied_at": timezone.now(),
                },
            )
            _attach_episode_audio(metadata, audio)

    except BaseException:
        for storage, name in owned_files:
            with suppress(Exception):
                storage.delete(name)
        raise

    return AudioCopyResult(
        audio_metadata=audio_import_metadata,
        audio=audio,
        audio_created=audio_created,
        file_copied=True,
    )


def _existing_audio_metadata(
    metadata: EpisodeSourceMetadata,
) -> EpisodeAudioImportMetadata | None:
    return (
        EpisodeAudioImportMetadata.objects.select_related("audio", "episode_metadata__episode")
        .filter(episode_metadata=metadata)
        .first()
    )


def _existing_audio_matches_source(
    audio_metadata: EpisodeAudioImportMetadata,
    source: AudioSourceSelection,
) -> bool:
    audio_file = cast(Any, audio_metadata.audio).mp3
    storage_name = cast(str, audio_metadata.storage_name)
    return (
        audio_metadata.source_url == source.url
        # An error page stored by an earlier import is no copy of the source.
        and not _is_text_content_type(cast(str, audio_metadata.source_content_type))
        and bool(storage_name)
        and audio_file.name == storage_name
        and audio_file.storage.exists(audio_file.name)
    )


def _editor_replaced_audio_file(audio_metadata: EpisodeAudioImportMetadata) -> bool:
    """True when the audio holds another existing file than the import stored."""
    audio_file = cast(Any, audio_metadata.audio).mp3
    storage_name = cast(str, audio_metadata.storage_name)
    return (
        bool(storage_name)
        and bool(audio_file.name)
        and audio_file.name != storage_name
        and audio_file.storage.exists(audio_file.name)
    )


def _audio_source_generation(metadata: EpisodeSourceMetadata) -> tuple[Any, ...]:
    return tuple(
        getattr(metadata, name)
        for name in (
            "episode_id",
            "matching_key",
            "rss_guid",
            "simplecast_episode_id",
            "simplecast_audio_file_url",
            "simplecast_enclosure_url",
            "original_rss_enclosure_url",
            "audio_file_size",
            "duration_seconds",
            "source_updated_at",
        )
    )


def _select_audio_source(metadata: EpisodeSourceMetadata) -> AudioSourceSelection:
    if metadata.simplecast_audio_file_url:
        return AudioSourceSelection(
            url=cast(str, metadata.simplecast_audio_file_url),
            kind="simplecast_audio_file_url",
            generation=_audio_source_generation(metadata),
        )
    if metadata.simplecast_enclosure_url:
        return AudioSourceSelection(
            url=cast(str, metadata.simplecast_enclosure_url),
            kind="simplecast_enclosure_url",
            generation=_audio_source_generation(metadata),
        )
    if metadata.original_rss_enclosure_url:
        return AudioSourceSelection(
            url=cast(str, metadata.original_rss_enclosure_url),
            kind="rss_enclosure_url",
            generation=_audio_source_generation(metadata),
        )
    msg = f"Episode metadata has no audio source URL (id={metadata.pk})"
    raise ValueError(msg)


def _update_audio_record(
    audio: Audio,
    metadata: EpisodeSourceMetadata,
    source: AudioSourceSelection,
    *,
    downloaded: DownloadedAudio | None = None,
    downloaded_file: DownloadedAudioFile | None = None,
    storage_prefix: str = SAMPLE_AUDIO_STORAGE_PREFIX,
    owned_files: list[tuple[Any, str]] | None = None,
) -> None:
    audio_fields = cast(Any, audio)
    desired_user = audio_fields.user if audio_fields.user_id else _get_import_user()
    desired_duration = None
    duration_seconds = _metadata_duration_seconds(metadata)
    if duration_seconds is not None:
        desired_duration = timedelta(seconds=duration_seconds)
    desired_data = _audio_data(
        audio,
        metadata,
        source,
        downloaded=downloaded,
        downloaded_file=downloaded_file,
    )

    needs_save = False
    if audio_fields.user_id != desired_user.pk:
        audio_fields.user = desired_user
        needs_save = True
    if audio_fields.pk is None:
        # Later on the title and subtitle belong to the editors.
        audio_fields.title = metadata.source_title
        audio_fields.subtitle = _audio_subtitle(metadata)
        needs_save = True
    if audio_fields.duration != desired_duration:
        audio_fields.duration = desired_duration
        needs_save = True
    if audio_fields.data != desired_data:
        audio_fields.data = desired_data
        needs_save = True
    if downloaded is not None:
        audio_fields.mp3.save(
            _destination_audio_filename(metadata, downloaded, storage_prefix=storage_prefix),
            ContentFile(downloaded.content),
            save=False,
        )
        if owned_files is not None:
            owned_files.append((audio_fields.mp3.storage, audio_fields.mp3.name))
        needs_save = True
    if downloaded_file is not None:
        with downloaded_file.path.open("rb") as audio_file:
            audio_fields.mp3.save(
                _destination_audio_filename(
                    metadata,
                    downloaded_file,
                    storage_prefix=storage_prefix,
                ),
                File(audio_file),
                save=False,
            )
        if owned_files is not None:
            owned_files.append((audio_fields.mp3.storage, audio_fields.mp3.name))
        needs_save = True
    if downloaded is not None or downloaded_file is not None:
        # django-cast trusts a cached size only while it names the current file.
        size_file_names = dict(audio_fields.data.get("size_file_names") or {})
        size_file_names["mp3"] = audio_fields.mp3.name
        audio_fields.data = {**audio_fields.data, "size_file_names": size_file_names}
    if needs_save:
        audio.save(duration=False, cache_file_sizes=False)


def _attach_episode_audio(metadata: EpisodeSourceMetadata, audio: Audio) -> None:
    episode = cast(Episode, metadata.episode)
    episode_fields = cast(Any, episode)
    if episode_fields.podcast_audio_id == audio.pk:
        return
    if episode_fields.latest_revision_id is not None:
        # Editor-owned page (see _update_episode_page): keep the editor's audio
        # choice; the copied file stays available in the media library.
        return
    # An editor may have saved the page since it was read.
    if Episode.objects.filter(pk=episode.pk, latest_revision=None).update(podcast_audio=audio):
        episode_fields.podcast_audio = audio


def _audio_data(
    audio: Audio,
    metadata: EpisodeSourceMetadata,
    source: AudioSourceSelection,
    *,
    downloaded: DownloadedAudio | None,
    downloaded_file: DownloadedAudioFile | None = None,
) -> dict[str, Any]:
    data = dict(cast(Any, audio).data or {})
    data["django_chat_source"] = {
        "matching_key": metadata.matching_key,
        "source_url": source.url,
        "source_url_kind": source.kind,
    }
    byte_size = None
    if downloaded is not None:
        byte_size = len(downloaded.content)
    elif downloaded_file is not None:
        byte_size = downloaded_file.byte_size
    if byte_size is not None:
        sizes = dict(data.get("size") or {})
        sizes["mp3"] = byte_size
        data["size"] = sizes
    return data


def _audio_subtitle(metadata: EpisodeSourceMetadata) -> str:
    episode_number = cast(int | None, metadata.episode_number)
    if episode_number is None or episode_number <= 0:
        return ""
    return f"Episode {episode_number}"


def _downloaded_source_byte_size(
    metadata: EpisodeSourceMetadata,
    *,
    downloaded: DownloadedAudio | None,
    downloaded_file: DownloadedAudioFile | None,
) -> int | None:
    source_byte_size = _metadata_audio_file_size(metadata)
    if source_byte_size is not None:
        return source_byte_size
    if downloaded is not None:
        return downloaded.content_length
    if downloaded_file is not None:
        return downloaded_file.content_length
    return None


def _downloaded_copied_byte_size(
    *,
    downloaded: DownloadedAudio | None,
    downloaded_file: DownloadedAudioFile | None,
) -> int:
    if downloaded is not None:
        return len(downloaded.content)
    if downloaded_file is not None:
        return downloaded_file.byte_size
    msg = "Audio metadata cannot be written without a downloaded audio payload."
    raise ValueError(msg)


def _downloaded_audio_content_type(
    *,
    downloaded: DownloadedAudio | None,
    downloaded_file: DownloadedAudioFile | None,
) -> str:
    if downloaded is not None:
        return _audio_content_type(downloaded)
    if downloaded_file is not None:
        return _audio_file_content_type(downloaded_file)
    msg = "Audio metadata cannot be written without a downloaded audio payload."
    raise ValueError(msg)


def _destination_audio_filename(
    metadata: EpisodeSourceMetadata,
    downloaded: DownloadedAudio | DownloadedAudioFile,
    *,
    storage_prefix: str = SAMPLE_AUDIO_STORAGE_PREFIX,
) -> str:
    slug = (
        cast(str, metadata.simplecast_slug)
        or slugify(cast(str, metadata.source_title))
        or "episode"
    )
    # Leave room in Audio.mp3's 100-character field for cast_audio/, the
    # importer prefix, digest, full UUID and extension on overwrite backends.
    slug = slug[:16].strip("-") or "episode"
    identifier = (
        cast(str, metadata.simplecast_episode_id)
        or cast(str, metadata.rss_guid)
        or cast(str, metadata.matching_key)
        or cast(str, metadata.source_title)
    )
    digest = hashlib.sha256(identifier.encode()).hexdigest()[:12]
    extension = _audio_extension(downloaded)
    return f"{storage_prefix}/{slug}-{digest}-{uuid4().hex}{extension}"


def _metadata_audio_file_size(metadata: EpisodeSourceMetadata) -> int | None:
    return cast(int | None, metadata.audio_file_size)


def _metadata_duration_seconds(metadata: EpisodeSourceMetadata) -> int | None:
    return cast(int | None, metadata.duration_seconds)


def _audio_extension(downloaded: DownloadedAudio | DownloadedAudioFile) -> str:
    source_filename = downloaded.filename or ""
    suffix = Path(source_filename).suffix.lower()
    if suffix in {".mp3", ".m4a", ".oga", ".opus"}:
        return suffix
    guessed = mimetypes.guess_extension(downloaded.content_type or "")
    return guessed if guessed in {".mp3", ".m4a", ".oga", ".opus"} else ".mp3"


def _audio_file_content_type(downloaded: DownloadedAudioFile) -> str:
    if downloaded.content_type:
        return downloaded.content_type[:255]
    guessed_type, _ = mimetypes.guess_type(downloaded.filename or "")
    return (guessed_type or "audio/mpeg")[:255]


def _audio_content_type(downloaded: DownloadedAudio) -> str:
    if downloaded.content_type:
        return downloaded.content_type[:255]
    guessed_type, _ = mimetypes.guess_type(downloaded.filename or "")
    return (guessed_type or "audio/mpeg")[:255]


def _source_url_filename(source_url: str) -> str:
    return Path(unquote(urlparse(source_url).path)).name


def _optional_positive_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def _get_import_user() -> Any:
    user_model = get_user_model()
    existing = user_model._default_manager.filter(username=IMPORT_AUDIO_USERNAME).first()
    if existing is not None:
        return existing

    user = user_model(username=IMPORT_AUDIO_USERNAME, email="")
    user.set_unusable_password()
    user.save()
    return user


def _episode_metadata_fields(
    episode: Episode,
    episode_source: EpisodeSourceData,
) -> dict[str, Any]:
    rss = episode_source.rss
    simplecast = episode_source.simplecast

    return {
        "episode": episode,
        "matching_key": episode_source.matching_key,
        "rss_guid": episode_source.rss_guid or "",
        "simplecast_episode_id": episode_source.simplecast_episode_id or "",
        "simplecast_slug": episode_source.slug or "",
        "episode_number": episode_source.episode_number,
        "source_title": episode_source.title,
        "rss_source_url": rss.source_url if rss else "",
        "simplecast_source_url": simplecast.source_url if simplecast else "",
        "simplecast_api_url": simplecast.api_url if simplecast and simplecast.api_url else "",
        "simplecast_episode_url": (
            simplecast.episode_url if simplecast and simplecast.episode_url else ""
        ),
        "original_rss_enclosure_url": episode_source.rss_enclosure_url or "",
        "simplecast_enclosure_url": episode_source.simplecast_enclosure_url or "",
        "simplecast_audio_file_url": simplecast.audio_file_url
        if simplecast and simplecast.audio_file_url
        else "",
        "audio_file_size": simplecast.audio_file_size if simplecast else None,
        "duration_seconds": _duration_seconds(episode_source),
        "rss_description_html": rss.description_html if rss and rss.description_html else "",
        "rss_content_html": rss.content_html if rss and rss.content_html else "",
        "rss_is_explicit": rss.explicit if rss else None,
        "simplecast_description": (
            simplecast.description if simplecast and simplecast.description else ""
        ),
        "simplecast_long_description_html": simplecast.long_description_html
        if simplecast and simplecast.long_description_html
        else "",
        "simplecast_transcript_html": simplecast.transcript_html
        if simplecast and simplecast.transcript_html
        else "",
        "simplecast_is_explicit": simplecast.is_explicit if simplecast else None,
        "source_published_at": episode_source.published_at,
        "source_updated_at": simplecast.updated_at if simplecast else None,
    }


def _episode_uuid(episode_source: EpisodeSourceData) -> UUID | None:
    if not episode_source.rss_guid:
        return None
    try:
        return UUID(episode_source.rss_guid)
    except ValueError:
        return None


def _episode_body(episode_source: EpisodeSourceData) -> list[tuple[str, list[tuple[str, Any]]]]:
    overview = _episode_summary(episode_source)
    raw_detail = _episode_description(episode_source)
    body: list[tuple[str, list[tuple[str, Any]]]] = []
    if overview:
        body.append(("overview", [("paragraph", sanitize_show_note_html(overview))]))
    if raw_detail and raw_detail != overview:
        detail_blocks, _ = structured_show_note_detail_blocks(raw_detail)
        body.append(("detail", detail_blocks))
    if not body and episode_source.title:
        body.append(("overview", [("paragraph", sanitize_show_note_html(episode_source.title))]))
    return body


def _episode_summary(episode_source: EpisodeSourceData) -> str:
    simplecast = episode_source.simplecast
    rss = episode_source.rss
    if simplecast and simplecast.description:
        return simplecast.description
    if rss and rss.description_html:
        return rss.description_html
    return ""


def _episode_description(episode_source: EpisodeSourceData) -> str:
    simplecast = episode_source.simplecast
    rss = episode_source.rss
    if simplecast and simplecast.long_description_html:
        return simplecast.long_description_html
    if rss and rss.content_html:
        return rss.content_html
    return _episode_summary(episode_source)


def _episode_slug(episode_source: EpisodeSourceData) -> str:
    if episode_source.slug:
        return episode_source.slug
    if episode_source.episode_number is not None:
        return f"episode-{episode_source.episode_number}-{slugify(episode_source.title)}"
    return slugify(episode_source.title) or slugify(episode_source.matching_key)


def _episode_explicit_choice(episode_source: EpisodeSourceData) -> int:
    simplecast = episode_source.simplecast
    rss = episode_source.rss
    explicit = simplecast.is_explicit if simplecast and simplecast.is_explicit is not None else None
    if explicit is None and rss is not None:
        explicit = rss.explicit
    return _explicit_choice(explicit)


def _episode_publishing_number(episode_source: EpisodeSourceData) -> int | None:
    episode_number = episode_source.episode_number
    if (
        isinstance(episode_number, int)
        and not isinstance(episode_number, bool)
        and episode_number > 0
    ):
        return episode_number
    return None


def _episode_publishing_type(episode_source: EpisodeSourceData) -> str:
    if episode_source.rss is None or episode_source.rss.episode_type is None:
        return ""
    episode_type = episode_source.rss.episode_type.strip().lower()
    return episode_type if episode_type in VALID_EPISODE_TYPES else ""


def _episode_publishing_season(
    podcast: Podcast,
    episode_source: EpisodeSourceData,
) -> Season | None:
    simplecast = episode_source.simplecast
    season_number = simplecast.season_number if simplecast is not None else None
    if not isinstance(season_number, int) or isinstance(season_number, bool) or season_number <= 0:
        return None
    season_model = cast(Any, Season)
    season, _ = season_model.objects.get_or_create(podcast=podcast, number=season_number)
    return cast(Season, season)


def _explicit_choice(is_explicit: bool | None) -> int:
    if is_explicit is True:
        return 1
    if is_explicit is False:
        return 2
    return 3


def _duration_seconds(episode_source: EpisodeSourceData) -> int | None:
    simplecast = episode_source.simplecast
    rss = episode_source.rss
    if simplecast and simplecast.duration_seconds is not None:
        return simplecast.duration_seconds
    if rss and rss.duration_seconds is not None:
        return rss.duration_seconds
    return None


def _join_text(values: tuple[str, ...]) -> str:
    return ", ".join(values)


def _plain_text(value: str) -> str:
    return " ".join(strip_tags(value).split())


def _truncate(value: str, max_length: int) -> str:
    if len(value) <= max_length:
        return value
    return value[: max_length - 3].rstrip() + "..."


def _read_text(fixture_path: Path, filename: str) -> str:
    try:
        descriptor = os.open(fixture_path / filename, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("Fixture must be a regular file.")
            if metadata.st_size > TEXT_MAX_BYTES:
                raise ValueError("Fixture exceeded its byte budget.")
            content = source.read(TEXT_MAX_BYTES + 1)
            if len(content) > TEXT_MAX_BYTES:
                raise ValueError("Fixture exceeded its byte budget.")
        return content.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError("Fixture could not be read as a regular UTF-8 file.") from exc


def _fixture_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Fixture contains duplicate JSON members.")
        result[key] = value
    return result


def _read_json(fixture_path: Path, filename: str) -> dict[str, Any]:
    content = _read_text(fixture_path, filename)
    # Admission precedes recursive JSON construction. Quoted punctuation does
    # not count toward the depth/work budgets; json.loads validates syntax.
    depth = tokens = 0
    quoted = escaped = False
    for char in content:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{,:]}":
            tokens += 1
            if char in "[{":
                depth += 1
            elif char in "]}":
                depth -= 1
            if depth > 64 or tokens > 200_000:
                raise ValueError("Fixture exceeded its JSON structure budget.")
    try:
        payload = json.loads(content, object_pairs_hook=_fixture_json_pairs)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Fixture contains invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Fixture does not contain a JSON object.")
    return payload
