from __future__ import annotations

from typing import Any
from typing import cast as type_cast

from cast.filters import PostFilterset
from cast.models import Episode
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, render
from django.views.decorators.clickjacking import xframe_options_exempt

from django_chat.core.podcast import get_django_chat_podcast, get_django_chat_source_metadata

EPISODES_PER_PAGE = 20

# These views render episodes without Wagtail's `Page.serve()`, which is where
# page view restrictions are enforced. Every page lookup here must therefore use
# `.live().public()` so restricted podcasts and episodes stay private.


def active_filter_parameters(request: HttpRequest) -> QueryDict:
    parameters = request.GET.copy()
    parameters.pop("page", None)
    for key in list(parameters):
        values = [value for value in parameters.getlist(key) if value]
        if values:
            parameters.setlist(key, values)
        else:
            parameters.pop(key, None)
    return parameters


@xframe_options_exempt
def episode_embed(request: HttpRequest, episode_slug: str) -> HttpResponse:
    """Minimal player-only view suitable for `<iframe>` embedding on third-party sites."""
    podcast = get_django_chat_podcast(request)
    if podcast is None:
        raise Http404
    episode = get_object_or_404(
        Episode.objects.live().public().child_of(podcast), slug=episode_slug
    )
    template_base_dir = podcast.get_template_base_dir(type_cast(Any, request))
    type_cast(Any, request).cast_site_template_base_dir = template_base_dir
    return render(
        request,
        "cast/django_chat/episode_embed.html",
        {
            "episode": episode,
            "page": episode,
            "podcast": podcast,
            "template_base_dir": template_base_dir,
        },
    )


def podcast_episode_index(request: HttpRequest) -> HttpResponse:
    podcast = get_django_chat_podcast(request)
    if podcast is None:
        raise Http404

    # The list template reads each row's duration from its audio, and the episode
    # number and duration from the imported source metadata where the page has
    # none; join both in instead of one query per row.
    base_qs = (
        Episode.objects.live()
        .public()
        .child_of(podcast)
        .select_related("django_chat_source_metadata", "podcast_audio")
        .order_by("-visible_date")
    )
    filterset = PostFilterset(data=request.GET, queryset=base_qs)
    filtered_qs = filterset.qs

    paginator = Paginator(filtered_qs, EPISODES_PER_PAGE)
    page_number = request.GET.get("page", 1)
    page_obj = paginator.get_page(page_number)

    posts = list(page_obj.object_list)
    for post in posts:
        type_cast(Any, post).page_url = post.get_url(request=request)

    parameters = active_filter_parameters(request)
    parameters_querystring = parameters.urlencode()
    parameters_suffix = "&" + parameters_querystring if parameters_querystring else ""

    clear_search_parameters = parameters.copy()
    clear_search_parameters.pop("search", None)
    clear_search_querystring = clear_search_parameters.urlencode()
    clear_search_url = request.path
    if clear_search_querystring:
        clear_search_url = f"{clear_search_url}?{clear_search_querystring}"

    template_base_dir = podcast.get_template_base_dir(type_cast(Any, request))
    type_cast(Any, request).cast_site_template_base_dir = template_base_dir
    canonical_url = request.build_absolute_uri(podcast.get_url(request=request) or request.path)
    source_metadata = get_django_chat_source_metadata(request)

    previous_page_number = page_obj.previous_page_number() if page_obj.has_previous() else None
    next_page_number = page_obj.next_page_number() if page_obj.has_next() else None

    return render(
        request,
        "cast/django_chat/blog_list_of_posts.html",
        {
            "page": podcast,
            "blog": podcast,
            "podcast": podcast,
            "posts": posts,
            "object_list": posts,
            "page_obj": page_obj,
            "paginator": paginator,
            "is_paginated": page_obj.has_other_pages(),
            "page_number": page_obj.number,
            "has_previous": page_obj.has_previous(),
            "previous_page_number": previous_page_number,
            "has_next": page_obj.has_next(),
            "next_page_number": next_page_number,
            "parameters": parameters_suffix,
            "has_filters": bool(parameters_querystring),
            "clear_search_url": clear_search_url,
            "filterset": filterset,
            "canonical_url": canonical_url,
            "source_metadata": source_metadata,
            "template_base_dir": template_base_dir,
        },
    )
