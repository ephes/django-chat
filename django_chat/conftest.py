"""Shared fixtures: import the sample catalog once per test module.

Most page, feed and transcript tests start from the same imported sample
catalog. Importing it takes longer than what most of them check, so these
fixtures import it once per module inside a transaction. Every test then runs
in its own savepoint on top (pytest-django's normal test transaction), so
nothing it writes reaches the next test.

Tests of the importer itself, and tests that need an empty catalog or real
commits (``transaction=True``), belong in modules without these fixtures.
"""

from __future__ import annotations

import shutil
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import cache
from django.db import transaction
from django.test import override_settings

from django_chat.imports.import_sample import (
    DownloadedAudio,
    SampleImportResult,
    import_django_chat_sample,
)


def fake_audio_download(source_url: str) -> DownloadedAudio:
    content = f"fake audio bytes for {source_url}".encode()
    return DownloadedAudio(
        content=content,
        content_type="audio/mpeg",
        content_length=len(content),
        filename="sample.mp3",
    )


def _require_whole_module(request: pytest.FixtureRequest, fixture_name: str) -> None:
    """Refuse modules in which some database tests would see the catalog unasked."""
    others = []
    for item in request.session.items:
        if item.path != request.path:
            continue
        marker = item.get_closest_marker("django_db")
        fixtures = set(getattr(item, "fixturenames", ()))
        real_commits = bool(fixtures & {"transactional_db", "live_server"}) or (
            marker is not None and marker.kwargs.get("transaction")
        )
        uses_database = marker is not None or "db" in fixtures
        if real_commits or (uses_database and fixture_name not in fixtures):
            others.append(item.name)
    if others:
        pytest.fail(
            f"{fixture_name} stays imported for the whole module, but these database tests "
            f"do not use it or need real commits: {', '.join(others)}",
            pytrace=False,
        )


@contextmanager
def _imported_until_exit(
    blocker: Any, media_root: Path, **import_options: Any
) -> Generator[SampleImportResult]:
    """Import in a transaction that stays open, then roll it back.

    Database access is allowed only for the import and the rollback, so tests
    without the ``django_db`` marker stay blocked.
    """
    with blocker.unblock(), ExitStack() as stack:
        stack.enter_context(transaction.atomic())
        with override_settings(MEDIA_ROOT=media_root):
            result = import_django_chat_sample(**import_options)
        open_transaction = stack.pop_all()
    yield result
    with blocker.unblock(), open_transaction:
        transaction.set_rollback(True)


@pytest.fixture(scope="module")
def _module_sample_catalog(
    request: pytest.FixtureRequest,
    django_db_setup: None,
    django_db_blocker: Any,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[SampleImportResult]:
    _require_whole_module(request, "sample_catalog")
    media_root = tmp_path_factory.mktemp("sample-media")
    with _imported_until_exit(django_db_blocker, media_root) as result:
        yield result


@pytest.fixture(scope="module")
def _module_sample_catalog_with_audio(
    request: pytest.FixtureRequest,
    django_db_setup: None,
    django_db_blocker: Any,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[SampleImportResult, Path]]:
    _require_whole_module(request, "sample_catalog_with_audio")
    media_root = tmp_path_factory.mktemp("sample-media")
    with _imported_until_exit(
        django_db_blocker, media_root, copy_audio=True, audio_downloader=fake_audio_download
    ) as result:
        yield result, media_root


@pytest.fixture
def sample_catalog(_module_sample_catalog: SampleImportResult, db: None) -> SampleImportResult:
    """The imported sample catalog without audio, as if imported for this test."""
    cache.clear()
    return deepcopy(_module_sample_catalog)


@pytest.fixture
def sample_catalog_with_audio(
    _module_sample_catalog_with_audio: tuple[SampleImportResult, Path],
    db: None,
    settings: Any,
    tmp_path: Path,
) -> SampleImportResult:
    """The imported sample catalog; its audio files are copied to ``tmp_path``.

    ``MEDIA_ROOT`` is ``tmp_path`` for the test, so files it writes or deletes
    are its own.
    """
    result, media_root = _module_sample_catalog_with_audio
    shutil.copytree(media_root, tmp_path, dirs_exist_ok=True)
    settings.MEDIA_ROOT = tmp_path
    cache.clear()
    return deepcopy(result)
