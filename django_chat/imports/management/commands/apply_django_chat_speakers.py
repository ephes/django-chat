"""Publish the speaker names of a transcribed Django Chat episode."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.urls import reverse

from django_chat.imports.new_episode import (
    NewEpisodeError,
    apply_speakers,
    resolve_episode,
    seed_guest_voice_reference,
)


class Command(BaseCommand):
    help = (
        "Apply the known-speaker suggestions of an episode's transcript and report the "
        "passages per speaker and those without one. With --seed-guest-voice-reference, also "
        "give the guest a voice reference once every passage has a speaker or is set to "
        "*No name* in the review."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("episode", help="Wagtail page ID or slug of the episode.")
        parser.add_argument(
            "--seed-guest-voice-reference",
            action="store_true",
            help="After the review: seed an approved 30-second voice reference for the guest.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            episode = resolve_episode(options["episode"])
            lines, unnamed = apply_speakers(episode)
            for line in lines:
                self.stdout.write(line)
            transcript_id = episode.podcast_audio.transcript.pk
            review_url = (
                reverse("cast-transcript:edit", args=(transcript_id,))
                + "?review_filter=unnamed#segment-review"
            )
            if unnamed:
                self.stdout.write(f"Review: {review_url} (filter 'Without a speaker').")
            if options["seed_guest_voice_reference"]:
                if unnamed:
                    raise CommandError(
                        "Passages without a speaker remain. Give each one a speaker or "
                        "*No name* in the review before seeding."
                    )
                for line in seed_guest_voice_reference(episode, apply=True):
                    self.stdout.write(line)
        except NewEpisodeError as error:
            raise CommandError(str(error)) from error
