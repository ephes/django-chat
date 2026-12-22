"""Import the newest Django Chat episodes after checking their RSS GUIDs."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from django_chat.imports.import_catalog import (
    dry_run_catalog_import,
    import_django_chat_catalog,
    load_live_catalog_source_data,
    timed_stream_audio_downloader,
)
from django_chat.imports.import_sample import (
    ImportPlan,
    SampleImportResult,
    hidden_episode_warnings,
)


class Command(BaseCommand):
    help = (
        "Import the newest episodes of the live feed with audio. The newest feed entries must "
        "be exactly the given RSS GUIDs. Without --apply only the plan is shown."
    )

    def create_parser(self, prog_name: str, subcommand: str, **kwargs: Any) -> CommandParser:
        parser = super().create_parser(prog_name, subcommand, **kwargs)
        # The staging recipe backs up the database when it sees --apply; an
        # abbreviation such as --app must not import without that backup.
        parser.allow_abbrev = False
        return parser

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--guid",
            action="append",
            required=True,
            dest="guids",
            help="RSS GUID of a new episode; repeat for several. They must be the newest entries.",
        )
        parser.add_argument("--apply", action="store_true", help="Import and copy the audio.")
        parser.add_argument(
            "--timeout", type=float, default=30.0, help="Per-request timeout in seconds."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        expected = set(options["guids"])
        catalog = load_live_catalog_source_data(
            timeout=float(options["timeout"]), max_episodes=len(expected)
        )
        episodes = catalog.source_data.episodes
        if {episode.rss_guid for episode in episodes} != expected:
            found = ", ".join(sorted(str(episode.rss_guid) for episode in episodes))
            raise CommandError(f"The newest feed entries are {found}. Recheck the source GUIDs.")
        if any(
            episode.simplecast is None or episode.simplecast.source_kind != "detail"
            for episode in episodes
        ):
            raise CommandError("A Simplecast detail record is missing. Retry the fetch.")
        if catalog.failed_podcast_requests:
            failed = ", ".join(catalog.failed_podcast_requests)
            raise CommandError(f"Simplecast requests failed: {failed}. Retry the fetch.")
        for episode in episodes:
            self.stdout.write(f"{episode.rss_guid} {episode.title}")
        if not options["apply"]:
            plan = dry_run_catalog_import(catalog)
            self.stdout.write(str(plan))
            self._report_hidden_episodes(plan)
            self.stdout.write("Plan only. Rerun with --apply to import.")
            return
        result = import_django_chat_catalog(
            catalog,
            copy_audio=True,
            audio_downloader=timed_stream_audio_downloader(float(options["timeout"])),
        ).import_result
        self.stdout.write(
            f"Episodes created: {result.episodes_created}. "
            f"Audio files copied: {result.audio_copied}."
        )
        self._report_hidden_episodes(result)

    def _report_hidden_episodes(self, result: SampleImportResult | ImportPlan) -> None:
        for line in hidden_episode_warnings(result):
            self.stdout.write(self.style.WARNING(line))
