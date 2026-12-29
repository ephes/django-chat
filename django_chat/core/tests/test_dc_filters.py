from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from django_chat.core.templatetags.dc_filters import (
    duration_minutes,
    has_speaker_labels,
    platform_icon,
    split_amazon_audible,
    transcript_timestamp,
    with_speaker_changes,
    youtube_first,
)


def _seg(text: str, speaker: str = "", start: str = "00:00:00.000") -> dict:
    return {"start": start, "text": text, "speaker": speaker}


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (4663, "78 MIN"),
        (60, "1 MIN"),
        (29, "0 MIN"),
        (None, ""),
        (0, ""),
        (timedelta(minutes=78, seconds=5), "78 MIN"),
        (timedelta(0), ""),
    ],
)
def test_duration_minutes_formats_or_returns_empty(seconds, expected):
    assert duration_minutes(seconds) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("00:05:07.24", "05:07.2"),
        ("00:05:07.25", "05:07.3"),  # halves round up
        ("00:12:59.97", "13:00.0"),  # rounding carries into the minute
        ("00:59:59.96", "60:00.0"),
        ("01:00:59.96", "61:00.0"),
        ("01:18:00.000", "78:00.0"),  # hours fold into minutes
        ("12:59.99", "13:00.0"),  # MM:SS.mmm input
        ("03:04.5", "03:04.5"),
        ("00:00:00.000", "00:00.0"),
        ("00:00:00.04", "00:00.0"),
    ],
)
def test_transcript_timestamp_rounds_whole_timestamp(value, expected):
    assert transcript_timestamp(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "garbage",
        "1:2:3:4",
        "aa:bb",
        "00:xx:01.0",
        "00:00:-1.0",
        "-1:00:00.0",
        "00:00:nan",
        "00:00:inf",
        "00:00:1e28",
        "00:00:1e999999999",
        "00:00:1_0.0",
        "00:00:+1.0",
        "12",
    ],
)
def test_transcript_timestamp_passes_unrecognised_input_through(value):
    assert transcript_timestamp(value) == value


@pytest.mark.parametrize("value", [None, ""])
def test_transcript_timestamp_empty(value):
    assert transcript_timestamp(value) == ""


@pytest.mark.parametrize(
    "name,expected_suffix",
    [
        ("Apple Podcasts", "/apple-podcasts.svg"),
        ("apple podcasts", "/apple-podcasts.svg"),
        ("  Spotify  ", "/spotify.svg"),
        ("Amazon Music and Audible", "/amazon-music.svg"),
        ("Amazon Music", "/amazon-music.svg"),
        ("Audible", "/audible.svg"),
        ("Pocketcast", "/pocket-casts.svg"),
    ],
)
def test_platform_icon_returns_static_url_for_known_names(name, expected_suffix):
    assert platform_icon(name).endswith(expected_suffix)


@pytest.mark.parametrize("value", [None, "", "unknown platform", 123, object()])
def test_platform_icon_returns_empty_for_unknown_or_non_string(value):
    assert platform_icon(value) == ""


def _link(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name, url=f"https://example.test/{name.lower()}")


def test_youtube_first_moves_youtube_to_front():
    links = [_link("Apple Podcasts"), _link("Overcast"), _link("YouTube"), _link("Spotify")]
    ordered = youtube_first(links)
    assert [link.name for link in ordered] == ["YouTube", "Apple Podcasts", "Overcast", "Spotify"]


def test_youtube_first_is_noop_when_youtube_already_first():
    links = [_link("YouTube"), _link("Apple Podcasts")]
    assert youtube_first(links) == links


def test_youtube_first_is_noop_when_youtube_absent():
    links = [_link("Apple Podcasts"), _link("Spotify")]
    assert [link.name for link in youtube_first(links)] == ["Apple Podcasts", "Spotify"]


def test_split_amazon_audible_replaces_combined_entry_with_two_links():
    combined = _link("Amazon Music and Audible")
    spotify = _link("Spotify")
    result = split_amazon_audible([combined, spotify])
    names = [link.name for link in result]
    assert names == ["Amazon Music", "Audible", "Spotify"]
    amazon, audible = result[0], result[1]
    assert amazon.url == combined.url
    assert audible.url.startswith("https://www.audible.de/podcast/Django-Chat/")


def test_split_amazon_audible_is_noop_when_combined_entry_absent():
    spotify = _link("Spotify")
    result = split_amazon_audible([spotify])
    assert result == [spotify]


@pytest.mark.parametrize(
    "segments,expected",
    [
        ([], False),
        (None, False),
        ([_seg("hi"), _seg("there")], False),
        ([_seg("hi"), _seg("there", speaker="  ")], False),
        ([_seg("hi"), _seg("there", speaker="Will Vincent")], True),
    ],
)
def test_has_speaker_labels(segments, expected):
    assert has_speaker_labels(segments) is expected


def test_with_speaker_changes_labels_only_on_change():
    segments = [
        _seg("intro"),  # no speaker
        _seg("a", speaker="Carlton Gibson"),  # change -> label
        _seg("b", speaker="Carlton Gibson"),  # same -> no label
        _seg("c", speaker="Will Vincent"),  # change -> label
        _seg("d", speaker="Carlton Gibson"),  # change back -> label
    ]
    assert [row["show_label"] for row in with_speaker_changes(segments)] == [
        False,
        True,
        False,
        True,
        True,
    ]


def test_with_speaker_changes_relabels_after_unlabelled_gap():
    # An empty-speaker segment between two runs of the same speaker counts as a
    # gap, so the speaker is labelled again when they resume.
    segments = [
        _seg("a", speaker="Carlton Gibson"),
        _seg("ad read"),  # no speaker
        _seg("b", speaker="Carlton Gibson"),
    ]
    assert [row["show_label"] for row in with_speaker_changes(segments)] == [True, False, True]


def test_with_speaker_changes_preserves_segment_fields():
    [row] = with_speaker_changes([_seg("hello", speaker="Will Vincent", start="00:00:05.000")])
    assert row["text"] == "hello"
    assert row["speaker"] == "Will Vincent"
    assert row["start"] == "00:00:05.000"


def test_with_speaker_changes_handles_empty():
    assert with_speaker_changes([]) == []
    assert with_speaker_changes(None) == []
