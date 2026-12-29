from __future__ import annotations

import pytest
from cast.models import Episode, Podcast
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from django_chat.core.apps import PODCAST_ADMIN_DEFAULT_ORDERING
from django_chat.imports.import_sample import import_django_chat_sample


@pytest.mark.django_db
@override_settings(FILE_UPLOAD_MAX_MEMORY_SIZE=0)
def test_disk_backed_video_reaches_form_validation(admin_client: Client) -> None:
    # A disk-backed upload used to fail during form construction, before validation.
    response = admin_client.post(
        reverse("cast:api:editor_media_videos"),
        {"title": "Trailer", "original": SimpleUploadedFile("trailer.txt", b"invalid")},
    )

    assert response.status_code == 400
    assert "original" in response.json()["errors"]


def test_episode_editor_exposes_comments_enabled_toggle() -> None:
    assert any(
        getattr(panel, "field_name", None) == "comments_enabled" for panel in Episode.content_panels
    )


@pytest.mark.django_db
def test_podcast_explorer_defaults_to_episode_publish_date_order(client: Client) -> None:
    import_django_chat_sample()
    podcast = Podcast.objects.get(slug=settings.DJANGO_CHAT_PODCAST_SLUG)
    preview = Episode.objects.get(slug="preview")
    user = get_user_model().objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="password",
    )
    client.force_login(user)

    Page.objects.filter(pk=preview.pk).update(latest_revision_created_at=timezone.now())
    response = client.get(reverse("wagtailadmin_explore", args=[podcast.pk]))

    assert response.status_code == 200
    assert response.context["ordering"] == PODCAST_ADMIN_DEFAULT_ORDERING
    assert [page.slug for page in response.context["pages"][:3]] == [
        "django-tasks-jake-howard",
        "boost-your-github-dx-adam-johnson",
        "pycon-us-2026-elaine-wong-jon-banafato",
    ]


@pytest.mark.django_db
def test_sidebar_page_explorer_lists_children_for_editors_only(admin_client: Client) -> None:
    # The Wagtail sidebar loads its page tree from this API.
    root = Page.objects.get(depth=1)
    children = [page.pk for page in root.get_children()]
    assert children
    url = reverse("wagtailadmin_api:explorer", args=[root.pk])

    response = admin_client.get(url)

    assert response.status_code == 200
    data = response.json()
    assert data["page"]["id"] == root.pk
    assert [child["id"] for child in data["children"]["items"]] == children
    anonymous = Client().get(url)
    assert anonymous.status_code == 302
    assert anonymous["Location"].startswith(reverse("wagtailadmin_login"))
