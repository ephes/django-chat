"""Assign guest and hosts to a new Django Chat episode and enable diarization."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from django_chat.imports.new_episode import (
    NewEpisodeError,
    apply_prepare,
    plan_prepare,
    resolve_episode,
)


class Command(BaseCommand):
    help = (
        "Prepare a new episode for transcription: the guest (by default from the title and the "
        "first show-note link), Will Vincent and Carlton Gibson with their usual links, and "
        "diarization. Plan only without --apply."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("episode", help="Wagtail page ID or slug of the episode.")
        parser.add_argument(
            "--guest-name", help="Guest name; default: the part of the title after ' - '."
        )
        parser.add_argument(
            "--guest-url", help="Guest website for a new guest; default: the first show-note link."
        )
        parser.add_argument("--apply", action="store_true", help="Write the assignments.")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            episode = resolve_episode(options["episode"])
            plan = plan_prepare(
                episode, guest_name=options["guest_name"], guest_url=options["guest_url"]
            )
        except NewEpisodeError as error:
            raise CommandError(str(error)) from error
        for line in plan.lines:
            self.stdout.write(line)
        if not options["apply"]:
            self.stdout.write("Plan only. Check guest name and link, then rerun with --apply.")
            return
        apply_prepare(plan)
        self.stdout.write(
            "Prepared." if not plan.already_prepared else "Contributors were already assigned."
        )
