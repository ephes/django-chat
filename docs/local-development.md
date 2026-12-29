# Local Development

Django Chat requires Python 3.15.2 or newer within the 3.15 series and uses
`uv` for dependency management. `.python-version`, CI, and deployment
configuration pin 3.15.3 (since 2026-12-11; 3.15.2 before). uv 0.14.0 and newer
download it on their own during `just install`. uv 0.13.14 and older end at
3.15.2 or earlier; update uv, or install 3.15.3 from uv's catalog at the
astral-sh/uv commit that added it:

```sh
UV_PYTHON_DOWNLOADS_JSON_URL=https://raw.githubusercontent.com/astral-sh/uv/d228b22887770685ad2c1110e4d07105c0e3026a/crates/uv-python-managed/download-metadata.json \
  uv python install 3.15.3
```

CI pins an older uv and sets the same variable. Ruff and ty target Python 3.15.

### Framework And Python Compatibility

The lock uses [Django 6.1.4](https://www.djangoproject.com/download/) and
[Wagtail 8.1.1](https://docs.wagtail.org/en/stable/releases/8.1.1.html)
(`>=8.1,<8.2`) with django-cast from its `develop` branch (`uv.lock` has
the commit). The editor API supports creating contributors by slug. A
diarization probe without a file no longer blocks the following audio upload. The lock also retains the fix
for video uploads that Django spools to disk above
`FILE_UPLOAD_MAX_MEMORY_SIZE` (2.5 MB by default). The December 15 refresh
raised both frameworks to their December security releases. The
2026-10-25 refresh had raised the minimum versions to Django 6.1.2 and
Wagtail 8.0.1, which include security fixes.

[Python 3.15.2](https://www.python.org/downloads/release/python-3152/)
replaced 3.15.1 (October 21, 2026) in the October 29, 2026 update.
[Wagtail's compatibility table](https://docs.wagtail.org/en/stable/releases/upgrading.html)
lists Python 3.11 to 3.15 for Wagtail 8.1, the first release with formal 3.15
support.
[Django's compatibility table](https://docs.djangoproject.com/en/6.1/faq/install/)
lists 3.15 support starting with Django 6.1.3, which the locked Django 6.1.4
includes.

Keep `.python-version` and the Python version of ops-control's pyinfra
`django_chat` site (`app.python`) aligned when upgrading the deployment
interpreter. Both now pin 3.15.3. Install with `just install`
and run `just check`; Python 3.14, 3.15.0 and 3.15.1 no longer satisfy the project
requirement. uv 0.13.5 and older do not have a download entry for 3.15.2.

Local validation on October 25 passed all 487 Python tests and `just check`
on 3.15.1 (18 opt-in browser tests skipped). This is project-level evidence, not upstream
support or a staging deployment verification.

## Setup

You need [git](https://git-scm.com/), [just](https://just.systems/) and
[uv](https://docs.astral.sh/uv/). Get the code:

```sh
git clone https://github.com/ephes/django-chat.git
cd django-chat
```

Install or update dependencies:

```sh
just install
```

Create or update the local SQLite database:

```sh
just manage migrate
```

Run Django management commands through `just manage`:

```sh
just manage check
just manage createsuperuser
```

Import the sample episodes. Without an import there is no podcast page, and
`/episodes/` answers 404:

```sh
just manage import_django_chat_sample
```

Run the development server with media files on your disk, then open
`http://localhost:8000/episodes/` and, for the Wagtail admin,
`http://localhost:8000/cms/`:

```sh
just runserver-local-media
```

Maintainers with access to the staging secrets can use the staging
S3/CloudFront media backend instead, so that Wagtail images and episode media
stored there render locally:

```sh
just dev
```

The default settings module for `manage.py` is `config.settings.local`.
Local and test settings use SQLite and do not require PostgreSQL. `just dev`
requires `sops`, `yq`, an ops-control checkout and staging SOPS decrypt access.

## Tests And Quality Checks

Run tests:

```sh
just test
```

Tests that only need the imported sample catalog use the fixture
`sample_catalog`, or `sample_catalog_with_audio` for copied audio files
(`django_chat/conftest.py`). The import then runs once per test module, and
every test works in its own savepoint. All database tests of such a module must
use the same fixture; tests that need an empty catalog or real commits go into
another module.

Run linting:

```sh
just lint
```

Apply formatting:

```sh
just format
```

Check formatting without writing changes:

```sh
just format-check
```

Run smoke-level typechecking for local project code:

```sh
just typecheck
```

Run the combined local confidence check:

```sh
just check
```

`just check` runs linting, format checking, typechecking, and tests. Typechecking
is intentionally scoped to `config`, `django_chat`, and `manage.py` for now so
the command checks local code without taking on Django, Wagtail, or django-cast
internals as a strict typing target.

### Continuous Integration

`.github/workflows/ci.yml` runs only when started by hand (`workflow_dispatch`),
not on a push or pull request. The `check` job
runs the same steps as `just check` (`uv sync --locked`, ruff lint, ruff format
check, `ty`, pytest). Test settings use in-memory SQLite and local file storage,
so the `check` job needs no database service and no secrets; browser tests
stay skipped there. A separate `browser` job installs Chromium and its Linux
dependencies, sets `DJANGO_CHAT_BROWSER_TESTS=1`, and runs the full browser suite
against SQLite and local synthetic media. The `docs` job runs `just docs-check`
with locked dependencies. Neither job needs staging credentials or publishes
artifacts. The `migrate` job runs `manage.py migrate` against an empty
PostgreSQL 17 service database and an empty SQLite file, then
`makemigrations --check`. SQLite lets some migration-ordering mistakes slip
through (a data migration that saves a Wagtail page indexes it immediately, and
on PostgreSQL the failed insert into a not-yet-created `wagtailsearch` table
aborts the whole migration), so data migrations that save concrete pages must
depend on the `wagtailsearch` migrations they need. The
`audit` job runs `pip-audit` against `uv export --locked`; the git-sourced
`django-cast` dependency is reported as skipped because it has no version to
look up. Actions are pinned by commit SHA and the workflow has read-only
`contents` permission.

To reproduce the audit locally:

```sh
uv export --locked --no-hashes --no-emit-project -o /tmp/django-chat-requirements.txt
uvx pip-audit -r /tmp/django-chat-requirements.txt --disable-pip --no-deps
```

## Line Counts

Print repository line-count summaries by language, source/test split, area, and
directory:

```sh
just loc
```

During the `slopscope` pre-release phase, `just loc` installs `slopscope`
outside the project environment with `uv run --no-project --prerelease allow`
and explicit Rich support. Override `SLOPSCOPE_SPEC` with a local checkout when
developing or testing a sibling `slopscope` clone:

```sh
SLOPSCOPE_SPEC=../slopscope just loc
```

`slopscope` uses `cloc` when it is available and otherwise falls back to its
Python physical-line counter.

## Documentation Site

The Markdown files under `docs/` render as a documentation site with
[Zensical](https://zensical.org) (configured in `zensical.toml`). Serve it
locally with live reload:

```sh
just docs
```

It defaults to `localhost:8000`; pass a port to override it (for example when
`just dev` already holds 8000):

```sh
just docs 8001
```

Build a static copy into `site/` (gitignored) without serving:

```sh
just docs-build
```

The build validates internal links and heading anchors, so run `just docs-build`
after editing docs to catch broken cross-references. The CI gate, `just docs-check`,
also checks that every configured navigation page exists, then copies the docs
and configuration into temporary storage and runs `zensical build --strict`.
Warnings fail the gate; output and build cache are removed on completion.

## Browser Checks

Playwright is available in the development dependency group for local rendered
UI checks. After installing Python dependencies, install the Chromium browser
bundle once on a machine that needs browser-driven checks:

```sh
uv run python -m playwright install chromium
```

Run browser-driven JavaScript tests:

```sh
just test-browser
```

The browser tests are opt-in. The normal `just test` suite skips them unless
`DJANGO_CHAT_BROWSER_TESTS=1` is set, so day-to-day Python tests do not require
a local browser install. Geometry checks await the bundled web fonts; desktop
directory links use compact padding to fit all seven full labels. CI always enables the separate Chromium suite; on Linux,
install browser system dependencies with
`uv run --locked python -m playwright install --with-deps chromium`.

## Git Hooks

This repo uses `prek` as the hook runner. Install the hooks after dependencies
are available:

```sh
uv run prek install
```

Run the configured hooks across the repository:

```sh
uv run prek run --all-files
```

The hook configuration runs basic file hygiene checks, Ruff lint/format hooks,
and the same scoped `ty` typecheck used by `just typecheck`.

Ruff skips Django migration files. Once app migrations exist, they should stay
reviewable but should not drive lint or format churn from generated code.

## Source Data Fixtures

Slice 3 includes a read-only parser foundation for public Django Chat source
data. Tests parse committed fixtures from
`django_chat/imports/tests/fixtures/django_chat_source/` and do not require
network access.

The fixture set contains a latest/oldest sample from the canonical RSS feed,
minimized Simplecast podcast metadata, latest and oldest episode-list pages,
representative episode detail responses with transcript HTML where Simplecast
exposes it, site menu/social links, and distribution links.

Refresh the fixtures only when intentionally updating the source-data baseline:

```sh
just manage capture_django_chat_source_fixtures --force
```

The capture command fetches public unauthenticated URLs and writes fixture
files only; it does not create database rows, Wagtail pages, django-cast
objects, media files, S3 objects, or transcript conversions. Review refreshed
fixtures before committing them and keep only public, non-secret source data.

Each response is limited to 16 MiB before UTF-8/JSON/XML decoding. `--timeout`
(default 30 seconds) must be finite and positive; response reads check a
monotonic transfer deadline. After opening the response, a watchdog interrupts
stalled body reads, including incomplete chunk framing, at the remaining
deadline. Connection setup, TLS and response headers use the requested socket
inactivity timeout. The public-address/DNS pinning and
redirect checks still apply to every URL, including source-provided links.
Malformed or oversized responses produce fixed `CommandError` diagnostics.

The complete selected corpus is fetched and serialized in a private sibling
staging directory before publication starts. Existing fixtures require
`--force`. Publication replaces each file atomically, removes obsolete files
listed by the previous manifest, and replaces the manifest last. Other files
are preserved. Fetch, validation and staging-write failures leave the old corpus
untouched; publication errors or interruptions restore its previous bytes and manifest.
Staging is removed after success or successful rollback. If rollback itself
fails, the command retains the complete private backup directory and a `recovery.json`
list of files to restore/remove, and reports failed restores for manual recovery.
Run capture with no concurrent readers or writers: this
is an exception rollback boundary, not a crash-durable multi-file transaction.
No fixture generation is published by CI, whose capture tests use synthetic
HTTP responses and injected filesystem failures only.

## Sample Import

The sample import adds a write-side local import for the committed source
fixture sample.
Run migrations first so the local SQLite database has the source metadata
tables:

```sh
just manage migrate
```

Import or update the Django Chat podcast page plus the representative episode
sample:

```sh
just manage import_django_chat_sample
```

The command reads
`django_chat/imports/tests/fixtures/django_chat_source/` by default and does
not use network access. It imports the latest five and oldest three fixture
episodes, enriches the available Simplecast detail fixtures, and creates or
updates one `cast.Podcast` page and eight `cast.Episode` pages. It stores RSS
GUIDs, Simplecast IDs and slugs, episode numbers, source URLs, original
enclosure URLs, duration, descriptions, long descriptions, and transcript HTML
in local source metadata rows so repeated runs do not duplicate pages or
metadata. It also stores fixture-derived Simplecast menu, social, and
distribution links in local metadata rows for template rendering. Valid podcast
publishing metadata is also copied onto django-cast's canonical fields:
positive episode numbers become `Episode.episode_number`, valid RSS episode
types (`full`, `trailer`, `bonus`) become `Episode.episode_type`, and valid
Simplecast season numbers create/reuse podcast-scoped `cast.Season` rows. The
historical preview source episode number `0` stays in source metadata only
because django-cast's canonical episode number field accepts positive integers.
The imported podcast also enables django-cast automatic episode numbering and
sets `Podcast.next_episode_number` to the next value after the highest existing
canonical episode number under that podcast, without lowering an already
advanced counter on re-import. Once the counter has been seeded, re-imports also
preserve an operator's later choice to disable automatic numbering. Future blank
full episodes created in Wagtail therefore receive the next podcast-scoped
number on first publish while numbering remains enabled.

The command creates a local `django-chat-importer` user with an unusable
password when no existing import user is available. Imported sample pages use
that user as their owner, and the audio-copy path reuses it for `Audio.user`.

Imported pages use the Django Chat django-cast theme (`cast/django_chat/...`).
The imported podcast index is available at `/episodes/`, imported episode
detail pages keep `/episodes/<slug>/`, and `/` redirects to `/episodes/`.
The `/episodes/` index is served by a small project view so metadata-only
sample imports remain browseable before audio has been copied; episode detail
pages and feed URLs still use django-cast/Wagtail routes.
Run the development server after importing the sample:

```sh
just runserver-local-media
```

Then browse:

- `http://localhost:8000/` redirects to the sample episode index.
- `http://localhost:8000/episodes/` renders the Django Chat-branded index
  with imported podcast app and video-platform links.
- `http://localhost:8000/episodes/feed/` renders the generated RSS subscribe
  page.
- `http://localhost:8000/episodes/django-tasks-jake-howard/` renders an
  imported episode detail page. After running the sample import with
  `--copy-audio`, the page renders django-cast's custom audio player;
  metadata-only imports show `Audio copy pending.` instead. The
  visible episode hero artwork is the static Django Chat SVG logo, even when
  the import has attached the original show artwork to `Podcast.cover_image`.

The sample import intentionally does not download, stream, copy, or attach MP3
files unless audio copying is requested explicitly. Original RSS and Simplecast
enclosure/audio URLs are stored in metadata, and Simplecast transcript HTML is
preserved in metadata only. It is not used for the public transcript UI.

Copy audio for the same eight fixture-backed sample episodes, and download
the show artwork as the Podcast page's `cover_image` (django-cast metadata and
player API) and `itunes_artwork` (podcast feed):

```sh
just manage import_django_chat_sample --copy-audio --copy-cover-image
```

The audio-copy path reuses the source metadata rows from the normal sample
import. For each episode, it chooses the Simplecast direct audio URL when
available, otherwise the Simplecast enclosure URL, otherwise the RSS enclosure
URL. It stores the downloaded file through Django's configured default media
storage, creates or updates a `cast.Audio` row, and attaches that row to
`cast.Episode.podcast_audio`.

`--copy-cover-image` downloads the show artwork URL recorded in
`PodcastSourceMetadata.image_url` and stores it twice: as a
`wagtail.images.Image` in `Podcast.cover_image` for django-cast metadata and
player API paths, and as `Podcast.itunes_artwork`, the only image the podcast
feed publishes (`itunes:image`). Podcast directories refuse a feed without it.
Episode detail pages render the static SVG logo directly instead of sending the Wagtail image
through the rendition pipeline. The custom player's inline Transcript panel is
available when an audio row has an attached django-cast `Transcript`. The flag
is idempotent: it only fills whichever of the two is missing, and does nothing
when both are set.
Project-level Open Graph and Twitter image tags use
`PodcastSourceMetadata.image_url` when available, falling back to the local
`og-image.png`; that social metadata path is separate from
`Podcast.cover_image`.

Repeated `--copy-audio` runs are idempotent for the sample: existing audio-copy
metadata rows are reused, files are not downloaded again when the source URL and
stored file name still match and the stored file exists, and no duplicate
episode pages, source metadata, link metadata, audio rows, or transcript rows
are created.

Both `--copy-audio` and `--copy-cover-image` download real bytes when run
without fake downloaders, so use them deliberately. Tests use in-memory
fakes and never require live network access or real S3.

## Comments

Comments are off by default at two independent levels:

1. The global `CAST_COMMENTS_ENABLED` flag (default `false`).
2. The podcast page's `comments_enabled` toggle. The Django Chat importer ships
   the podcast with `comments_enabled=False`, so flipping the global flag alone
   surfaces nothing.

Imported episodes default to `comments_enabled=True`, so enabling the podcast
turns comments on across the catalog. The episode-level toggle is for opt-out
exceptions.

To exercise comments locally:

1. Set `CAST_COMMENTS_ENABLED=true` in your `.env` (or export it) and restart
   `just runserver-local-media`.
2. In the Wagtail admin, open the podcast page (*Pages*, *Welcome to your new
   Wagtail site!*, *Django Chat*), tick **comments_enabled** and publish. To hide
   comments for one episode, untick **comments_enabled** in that episode's
   editor. Django Chat exposes the episode-level toggle because django-cast's
   `comments_are_enabled` gate supports per-episode opt-out.

With JavaScript enabled, posting is AJAX (inline, threaded replies, preview),
and `comment-enhance.js` sets `novalidate`, then validates on submit via the
Constraint Validation API: it renders field-specific copy ("Please enter your
name.", "Please enter a valid email address.", …; the browser's own
`validationMessage` is the fallback for unmapped constraints) into the site's
styled `.js-errors` markup (which also turns the field border red via
`.comment-field:has(.js-errors)`) and blocks the AJAX request until the form is
valid. With JavaScript disabled, the
form does a normal POST and redirects back, and the `required` / `type="email"`
attributes keep native validation (bubbles and all) as the fallback.
Identity is anonymous name/email only (the URL and title fields are excluded).
Spam handling uses django-cast's native `SpamFilter` (auto-publish + honeypot).
A model copied from the python-podcast corpus was seeded on staging on
2026-07-27 and turned out to be unusable — its ham class is all German, so it
classified English ham as spam at `p = 1.0`. Staging now runs a model retrained
on 2026-07-29 with Django Chat transcript lines as English ham. Locally there is
no `cast_spamfilter` row unless you create one, so the moderator publishes every
comment. See [Comment spam filter](spam-filter.md) for the measurements, the
operating-point trade-off, the four `manage.py` commands that retrain and install
a model, and why the admin "Retrain" action is destructive here.

### Post rate limit

django-cast (from 0.2.68) limits comment posting to
`CAST_COMMENTS_POST_RATE_LIMIT` posts (default `20`) per
`CAST_COMMENTS_POST_RATE_WINDOW` seconds (default `600`), counted over both
comment post views. Logged-in users are counted per user, anonymous visitors
per client address; previews are not counted. A further post gets
`429 Too Many Requests` with `Retry-After`, and the AJAX form shows the message
at the comment field. `0` disables the limit. Django Chat keeps the defaults and
sets neither variable.

The client address comes from Django REST framework's `get_ident`, which reads
`X-Forwarded-For` and falls back to `REMOTE_ADDR`. Staging and production sit
behind one local Traefik, which replaces any `X-Forwarded-For` the client sends
with the real client address, so `REST_FRAMEWORK["NUM_PROXIES"]` stays unset.
If another proxy or CDN is put in front of Traefik, Traefik's default drops
that proxy's `X-Forwarded-For`, so every visitor would arrive as the proxy's
address and share one budget. Then configure Traefik's
`forwardedHeaders.trustedIPs` for the upstream proxy (which must send a clean
client address) and set `NUM_PROXIES` to the number of proxies in the chain.
Setting `NUM_PROXIES` alone does not help. The counter lives in the default cache, which is shared by all
Gunicorn workers (file-based cache in production settings). Locally the
`LocMemCache` is per process, which is enough for the dev server.

### Author self-edit and delete

When `CAST_COMMENTS_ALLOW_AUTHOR_EDITS` is on, a commenter can edit and delete
their own comments from the same browser session, for as long as the comment is
still public and unanswered (once someone replies, the controls disappear).
django-cast tracks ownership server-side in the session (`cast_owned_comments`),
never from anything the client supplies, so it requires a server-side session
backend — the project default (DB-backed sessions) qualifies; the
`signed_cookies` backend is rejected by a system check. Edits are re-moderated
(an edit can flip a comment back to "awaiting moderation"); deletes are soft
(staff can restore them from the Django admin).

The flag is **off by default per environment** (`base.py`) and **on by default
in local development** (`config/settings/local.py`), so it is already active on
the dev server once comments are enabled; set
`CAST_COMMENTS_ALLOW_AUTHOR_EDITS=false` in your `.env` to turn it off locally.
The edit/delete links and the inline editor only appear for comments the current
session owns, so to see them locally: enable comments (above), post a comment,
then reload the episode page — the `edit` / `delete` controls render next to
that comment's `reply` link. The behaviour is driven by the package's bundled
`ajaxcomments.js`. The delete confirmation, however, is rendered as the
site-styled `#comment-delete-dialog` modal: `comment-enhance.js` intercepts the
delete click and replays it once confirmed, in place of the bundled script's
native `window.confirm`.

## Full Catalog Import

The live catalog importer reads the canonical RSS feed and enriches it from
the public Simplecast podcast/site/distribution/episode endpoints when those
responses expose data. It does not use committed fixtures and does not require
Simplecast credentials.

Run a limited metadata import for local exercise:

```sh
just manage import_django_chat_catalog --max-episodes 3
```

Plan the same limited import and roll back database writes:

```sh
just manage import_django_chat_catalog --dry-run --max-episodes 3
```

Import metadata for the current full public catalog:

```sh
just manage import_django_chat_catalog
```

Attach the show artwork while importing metadata:

```sh
just manage import_django_chat_catalog --copy-cover-image
```

Copy audio only when you intend to transfer the catalog media. The full public
catalog was observed at about 11 GB in the research PRD, so do not run this
casually on local or staging:

```sh
just manage import_django_chat_catalog --copy-cover-image --copy-audio
```

Safe rerun behavior:

- Podcast, episode, source metadata, source link, and audio metadata rows are
  updated in place using RSS GUIDs, Simplecast IDs/slugs, and source-link keys.
- Episode pages that an editor has saved in Wagtail (any page revision exists)
  are editor-owned: re-imports refresh their source metadata rows but leave the
  page itself (title, slug, body, summary, keywords, explicit, publishing
  numbers, attached audio) untouched; `--copy-audio` still copies the file into
  the media library but does not re-attach it. Pages never edited in Wagtail keep following the source.
  A change an editor saves while an import is running is kept too: the import
  locks and reads each page again right before it writes it.
  The importer never sets the iTunes `block` flag; it keeps the model default on
  new pages and an editor's choice on existing ones.
- The podcast page follows the same rule: once it was saved in Wagtail, imports
  leave its title, slug, description, subtitle, author, email address, keywords,
  categories and `explicit` alone. The automatic episode numbering above still
  runs, and `--copy-cover-image` still adds a missing cover or feed artwork.
- A Simplecast outage never overwrites what is stored. If the episode list
  cannot be fetched completely, the command stops with an error before it
  imports anything. If a known episode comes back without its Simplecast data
  or detail record (failed detail request, `--simplecast-max-pages`), its page
  and source metadata stay unchanged, so its audio is not copied again; the
  command prints the slugs and `episodes_kept`. If the podcast, site or distribution-channel request fails,
  the podcast page, its source metadata and the menu, social and app links stay
  unchanged and the command prints a warning. A later complete run catches up.
- A new episode is created only with its Simplecast detail record. Without it
  the page would go live under a provisional address or without show notes. The
  command names the episodes it left out (`episodes_skipped`); a later run
  imports them. `import_django_chat_sample` still creates them from the RSS data.
- An episode that Simplecast marks as hidden (`is_hidden`) in its episode list or
  its detail record is not imported, even if the two disagree. The
  command names it (`episodes_hidden`); once it is shown again at the source,
  the next run imports it. An episode imported before it was hidden is neither
  deleted nor taken offline nor updated. The command names it as still public;
  unpublish it in Wagtail to hide it here too. Later imports keep it offline.
- A show-note link the importer cannot read, such as `https://[example].org`,
  loses its address and keeps its text. A menu, social or app link with such an
  address is left out. The rest of the import goes on.
- Audio copy uses streaming file transfer into Django storage, not whole-MP3
  in-memory reads.
- Existing copied audio is skipped when the stored file still exists and the
  recorded source URL still matches.
- A text response such as an HTML error page is refused as audio, also when the
  server sent it with status 200: the command stops with an error and stores
  nothing for that episode. An error page that an earlier import stored with a
  text content type is fetched again.
- An MP3 that an editor replaced in the imported audio is kept, together with
  the audio's title and other fields, even when the source audio changes. The
  import recognizes it by its file name, which differs from the recorded one.
- The import sets the title and subtitle of an audio only when it creates the
  audio. Later changes in Wagtail stay; a title corrected at the source does not
  reach an existing audio.
- Re-running the command re-fetches RSS and Simplecast metadata; it does not
  assume previous endpoint responses are still current. The per-episode
  Simplecast detail requests run six at a time (results keep the list order;
  a new episode with a failed detail is left out), so fetching the full catalog
  takes about 30 seconds instead of about two and a half minutes.
- `--copy-cover-image` skips the download once `Podcast.cover_image` and
  `Podcast.itunes_artwork` are both set; one that is already set stays as it is.
  New images also go into the page's latest Wagtail revision, for example an
  open draft, unless that revision has its own.

Operator controls:

- `--max-episodes N` limits RSS/list/detail import to the latest N episodes.
- `--timeout SECONDS` controls per-request source and media timeouts.
- `--simplecast-page-size N` controls the initial episode-list page size;
  later pages follow Simplecast's returned `next` URL.
- `--simplecast-max-pages N` stops Simplecast pagination after N pages. Known
  older episodes stay unchanged; new ones on later pages are left out.
- `--dry-run` fetches source data and rolls back database writes; it cannot be
  combined with `--copy-audio` or `--copy-cover-image`.

Tests use fake fetchers and fake streaming downloaders. Automated tests never
hit the live feed, Simplecast, real S3, or real MP3 files.

## Staging Transcript Import

This needs the staging secrets, like `just dev`.

Once local episodes have copied audio, pull the existing django-cast transcript
artifacts from the current staging system into the same S3/CloudFront media
backend used by `just dev`:

```sh
just import-staging-transcripts
```

Limit the import to one episode while checking behavior:

```sh
just import-staging-transcripts --slug django-tasks-jake-howard
```

The command fetches each staging episode page, reads the custom player's JSON
payload to locate the episode's Podlove transcript API, and stores local
`cast.Transcript` files in the same formats django-cast serves: Podlove JSON,
WebVTT, and DOTe. The `just` recipe uses the
staging media secrets so the artifacts are readable when you run `just dev`.
Use this `just` recipe rather than `just manage
import_django_chat_staging_transcripts` for normal local review, because the
lower-level command writes to whatever media storage is active in the current
environment. It does not read or render Simplecast transcript HTML.

## Feed Smoke Check

Slice 7 adds a deterministic local feed smoke check for the fixture-backed
sample. After running migrations and importing the sample with copied audio,
run:

```sh
just compare-feed
```

This invokes `compare_django_chat_sample_feed`, fetches the local
django-cast podcast feed route `/episodes/feed/podcast/mp3/rss.xml` through
Django, and compares it to the committed Simplecast RSS fixture at
`django_chat/imports/tests/fixtures/django_chat_source/rss_feed.xml`. The
command does not use live network access.

The strict smoke checks cover:

- show/feed title
- sample episode count
- item GUID order and GUID values
- item titles
- item publication dates
- positive item episode numbers in `itunes:episode` and `podcast:episode`
- valid RSS item episode types in `itunes:episodeType`
- generated iTunes and Podcasting 2.0 season tags for internally consistent
  imported seasons
- item durations when both feeds expose them
- enclosure presence and media type
- generated enclosure length against the copied byte size recorded in
  `EpisodeAudioImportMetadata.copied_byte_size`

Metadata-only imports are expected to fail this check with an actionable
message. django-cast excludes episodes without `podcast_audio` from podcast
feeds, so run:

```sh
just manage import_django_chat_sample --copy-audio --copy-cover-image
just compare-feed
```

The enclosure length policy is explicit: strict checking uses the bytes of the
file copied into configured media storage, not the source-reported Simplecast
byte size. `EpisodeAudioImportMetadata.source_byte_size` remains the source RSS
or Simplecast byte count, while `copied_byte_size` records the actual stored
file size. When tests use fake in-memory audio, copied sizes intentionally
differ from Simplecast source sizes; the feed smoke check reports that as a
warning, not a failure, as long as the generated feed length matches copied
bytes.

The preview item in the source fixture has `itunes:episode` value `0`.
Generated django-cast feeds intentionally omit `itunes:episode` and
`podcast:episode` for that item while preserving the source value in
`EpisodeSourceMetadata`; positive imported episode numbers are strict parity
checks.

Generated enclosure URLs are also warning-only when they differ from the
Simplecast fixture, because local filesystem media or a Django Chat S3 bucket
will naturally produce different URLs from Simplecast/Podtrac. The strict live
feed parity check below now covers the exhaustive comparison against the live
feed; production migration hardening still needs artwork size and namespace
validation, a full-catalog re-import, feed redirect or new-feed-url decisions,
and podcast-client testing before any cutover.

## Live Feed Parity Check

For production cutover, `compare_django_chat_live_feed` compares the **live**
Simplecast feed against a candidate self-hosted feed URL — the app-served
django-cast feed route a podcast client would actually fetch (staging now, the
production `djangochat.com` feed at cutover) — rather than the committed
fixture. Both feeds are fetched through the import SSRF guard (`safe_urlopen` —
scheme check, connect-time IP pinning, redirect re-validation):

```sh
just staging-manage compare_django_chat_live_feed --candidate-url https://djangochat.staging.django-cast.com/episodes/feed/podcast/mp3/rss.xml
```

The enclosure lengths are checked against the file sizes in the database the
command runs against, so run it on the site that serves the candidate feed.
`just compare-live-feed` runs it against the local database; that compares
everything else but fails for lack of sizes.

`--source-url` defaults to the live Simplecast feed
(`https://feeds.simplecast.com/WpQaX_cs`) and `--timeout` to 30 seconds. The
command prints a PASS/FAIL report and exits non-zero on any subscriber-affecting
regression, so it can gate the cutover. On top of the smoke-check rules above it
adds the strict cutover gates: any source GUID missing from the candidate, any
extra/unknown candidate GUID, a missing latest source episode, titles that
differ after whitespace normalization, and a candidate without show artwork
(`itunes:image`) all fail. Moved enclosure URLs,
source-reported-vs-copied byte lengths, and duration formatting that parses to
the same seconds stay warnings. As with the smoke check, enclosure-length truth
is the copied object size in `EpisodeAudioImportMetadata.copied_byte_size`.

Here a missing copied size fails, because the length is then unchecked, and so
does a length that is missing or not positive.

A real green run depends on the candidate catalog first being re-imported to the
current live item count; see
[`feed-cutover-analysis.md`](feed-cutover-analysis.md) Phase 2 for the cutover
sequence and the approved-difference policy.

## Catalog Performance Measurement

After importing sample or catalog data, measure the generated RSS feed and the
episode index through Django's test client:

```sh
just manage measure_django_chat_catalog
```

The command reports:

- generated podcast RSS route status, timing, item count, and query count
- latest-entries RSS route status, timing, item count, and query count
- live imported episode audio completeness for the selected podcast slug
- `/episodes/` response status, timing, and query count

Run it after a full catalog import for meaningful scale data. For
representative host review, `missing_audio` must be `0`; metadata-only catalog
imports and limited local smoke imports may report missing audio until
`--copy-audio` has been run deliberately. The limited three-episode exercise is
useful for command validation only. Lighthouse and Web Vitals checks remain
manual browser checks against deployed staging once the full catalog is
present. The command expects the selected podcast slug to exist and will raise
`Podcast.DoesNotExist` otherwise; run a sample or catalog import before
measuring a fresh database.

## Lighthouse And Web Vitals

Run Lighthouse/Web Vitals checks against deployed staging when preparing a host
handoff. Local sample data is useful for template iteration, but it does not
exercise the full catalog, deployed static files, media host, or player
network behavior.

The current repeatable staging workflow, command flags, report locations, final
scores, and known caveats are documented in
[`docs/lighthouse-performance.md`](lighthouse-performance.md).

## Environment Files

Local settings support a private `.env` file in the repository root. Start from
the safe placeholders in `.env.example` if you need local overrides:

```sh
DJANGO_READ_DOT_ENV_FILE=True
DJANGO_DEBUG=True
DJANGO_SECRET_KEY=change-me-for-local-development-only
# DJANGO_SETTINGS_MODULE=config.settings.local
# DJANGO_CHAT_WAGTAIL_ADMIN_BASE_URL=http://localhost:8000
# DATABASE_URL=sqlite:///db.sqlite3
```

`manage.py` defaults to `config.settings.local`, and pytest uses
`config.settings.test` from `pyproject.toml`. Most local development should not
need to set `DJANGO_SETTINGS_MODULE` explicitly.

Do not commit `.env`, `.env.*`, real secrets, or environment-specific
credentials. Test settings disable `.env` loading so local development values do
not leak into `pytest` runs.

`config.settings.local` includes a committed development-only fallback
`DJANGO_SECRET_KEY` so the scaffold runs without private setup. Use
`DJANGO_SECRET_KEY` in `.env` for local overrides. Deployment settings use
`config.settings.production` and the SOPS/age-encrypted staging secret in
ops-control; see `docs/deployment.md` and `docs/operations-boundary.md`.

`config.wsgi` and `config.asgi` currently default to `config.settings.local`
only for local scaffold ergonomics. The deployment role sets
`DJANGO_SETTINGS_MODULE=config.settings.production` in the rendered server
environment.

`WAGTAILADMIN_BASE_URL` defaults to `http://localhost:8000` for local
development and to `https://` plus the first allowed host in deployments.
`DJANGO_CHAT_WAGTAIL_ADMIN_BASE_URL` overrides it. Set only scheme and host,
without `/cms/`: Wagtail appends the full admin path to it in notification
mails.

`DJANGO_CHAT_PODCAST_SLUG` is the project-level slug for the imported podcast
page and its route prefix. It is hardcoded to `episodes` in
`config/settings/base.py`, producing `/episodes/`, `/episodes/feed/`, and
`/episodes/feed/rss.xml`. Change it only by editing that constant before
import or with a planned page reslug, because imported pages, feed URLs, and
host review documentation assume the same slug.

The site's views and its header resolve the podcast in one place,
`django_chat/core/podcast.py`: the live, public page with that slug directly
under the root page of the Wagtail site serving the request (the page that
answers `/episodes/`). Pages with the same slug elsewhere in the page tree are
never used. The episode list, episode pages, the feed page, the embed player
and the sponsor page all share this lookup, and it runs once per request.

## Media Storage

Local and test settings use filesystem media storage by default at the Django
settings level, and so does `just runserver-local-media`. `just dev` opts into
the staging S3/CloudFront media backend, for a local database that points at
Wagtail files in staging media storage. S3-compatible media storage
does not require or ship any credentials in the repository.

To run the local dev server against the same S3/CloudFront media backend used
by staging, use the encrypted staging SOPS file through `just dev`:

```sh
just dev
```

This reads ops-control's `secrets/staging/django-chat.yml` (from the checkout
at `OPS_CONTROL_DIR`, default `../ops-control`), maps the staging media secrets
to the `DJANGO_CHAT_*` settings variables, and starts `manage.py runserver`.
Override the encrypted secret path with `DJANGO_CHAT_STAGING_SECRET_FILE` when
needed. The command requires `sops`, `yq`, and an age key that can decrypt the
staging secret file.

`just runserver` is an alias for `just dev`. To bypass staging media and use
only local filesystem media, run:

```sh
just runserver-local-media
```

Set `DJANGO_CHAT_MEDIA_STORAGE_BACKEND=s3` only when you have a
Django Chat-specific bucket and access keys:

```sh
DJANGO_CHAT_MEDIA_STORAGE_BACKEND=s3
DJANGO_CHAT_S3_ACCESS_KEY_ID=...
DJANGO_CHAT_S3_SECRET_ACCESS_KEY=...
DJANGO_CHAT_S3_STORAGE_BUCKET_NAME=...
# Optional, depending on provider and serving setup:
# DJANGO_CHAT_S3_ENDPOINT_URL=https://s3.example.com
# DJANGO_CHAT_S3_REGION_NAME=eu-central-1
# DJANGO_CHAT_S3_CUSTOM_DOMAIN=media.djangochat.example.com
# DJANGO_CHAT_MEDIA_URL=https://media.djangochat.example.com/
# DJANGO_CHAT_S3_ADDRESSING_STYLE=virtual
# DJANGO_CHAT_S3_SIGNATURE_VERSION=s3v4
# DJANGO_CHAT_S3_QUERYSTRING_AUTH=False
# DJANGO_CHAT_S3_FILE_OVERWRITE=False
# DJANGO_CHAT_S3_DEFAULT_ACL=
# DJANGO_CHAT_S3_CACHE_CONTROL=max-age=604800, s-maxage=604800, must-revalidate
```

With S3 media enabled, `STORAGES["cast_public_transcripts"]` is intentionally
configured to the same S3 bucket/media host as `STORAGES["default"]`. Public
django-cast transcript artifacts remain in public media storage without relying
on the `cast_private_media` compatibility fallback. `STORAGES["cast_voice_references"]`
uses the same bucket/keyspace without the public media host and with signed
private defaults, so known-speaker sidecars and voice-reference clips are not
migrated to local disk during django-cast storage migrations.

Do not reuse Python Podcast media buckets or credentials for Django Chat.
Deployment-specific bucket creation and real SOPS/age secret files remain
operator-owned and must not be committed decrypted.

## Deployment Commands

Deployment is separate from local development and runs from ops-control; this
repo only offers shortcuts:

```sh
just deploy-static-check
just deploy-staging
```

`just deploy-static-check` verifies the package-bundled static manifests needed
by deployment without contacting a host. `just deploy-staging` runs it and then
`just deploy-one django-chat staging` in the ops-control checkout
(`OPS_CONTROL_DIR`, default `../ops-control`), which deploys with pyinfra. It
needs ops-control's tooling, an age key for the ops-control secrets and root
SSH access to the staging host. There is no
production deployment.

## Boundaries

This repo contains no deployment inventory, vars or secrets; those live in
ops-control. Decrypted secrets, age private keys, real host credentials, staging
bootstrap password handoff files, and private operator notes stay outside the
repo.

This repo now includes host review docs for the live staging path at
`https://djangochat.staging.django-cast.com`, but it does not include
exhaustive production feed parity, production DNS changes, feed redirects, or
production migration. Live staging has full-catalog metadata, copied audio for
all live imported episodes, a Voxhelm-generated transcript demo at
`/episodes/preview/transcript/`, and an enabled `cast_transcripts` worker for
Wagtail-triggered transcript generation. Full host review should follow the
current next-action guidance in
`docs/implementation-status.md`.

## Live import transfer limits

Default catalog metadata and staging transcript fetches accept at most 16 MiB
per response; cover images accept 20 MiB. Their transfer deadline is the
request timeout (60 seconds for sample covers). Audio copying allows at most
1 GiB per episode and 30 minutes for a complete body, with the existing
per-operation socket timeout. Reads are bounded, stalled bodies are interrupted,
and responses always close. Encoded bodies are rejected rather than inflated.
The destination policy, DNS pinning and redirect validation still apply.

Both audio paths verify Content-Length when supplied, otherwise the source
metadata size, before publishing. The actual temporary file size must also
match the downloader's byte count. Failed streamed downloads remove only their
owned partial file; an existing destination is never overwritten. Catalog
source byte counts remain provenance; a response's declared byte count takes
precedence when the served representation differs.

Audio publication compares the selected source URL/kind and its metadata
identity, size, duration and upstream update timestamp again under the metadata
row lock after downloading. A changed generation aborts with a rerun request;
no network operation holds that lock. Each new audio file uses a unique storage
key. If the audio/import-metadata/attachment transaction fails, only newly
owned keys are removed and the original exception is preserved. Previous or
shared files are retained. A later rollback of an enclosing caller transaction
can still leave an unreferenced new audio key; storage is not transactional.

Staging transcript input is validated before any files or transcript rows are
created/replaced. The Podlove response must be an object with at most 100,000
segment objects. Text must be a nonempty string of at most 16,384 characters;
speaker/voice labels are strings of at most 255 characters. Times use
HH:MM:SS.mmm (1–3 fractional digits), ordered starts and non-reversed intervals.
Optional integer millisecond fields must agree exactly. Missing/null millisecond
fields are derived using django-cast's public WebVTT parser. Empty/None-text
diarization gaps are skipped; other non-string text is rejected. WebVTT cue
text is escaped with django-cast's public helper, preventing extra cues from
embedded newlines or timing separators while JSON formats retain the text. Invalid input
skips that episode and preserves its transcript.

Every saved artifact, including the first file in an empty transcript, has an
ownership handle. If a later artifact or model save fails, rollback cleanup
removes the new keys while retaining previous files; cleanup errors do not
replace the original failure. Storage cleanup is best effort.

Staging transcript publication takes a stable audio-row lock and a transcript
row lock on the write database alias. Old artifacts retire through on-commit
callbacks on that alias, so an enclosing transaction rollback preserves the
previous database names and bytes. A successful sequence retires each previous
generation once. Storage has no rollback hook: if an enclosing transaction
rolls back after this function returns, new keys may be abandoned. Reconcile
objects under `cast_transcript/django-chat-staging/` against all three transcript
file fields on the same database, after imports/transactions are quiescent;
remove only confirmed unreferenced keys, retaining referenced/shared files.

Import URL diagnostics are safe to retain: URL-policy errors and fetch-open
failures use bounded classifications and a stable SHA-256 identifier. Userinfo,
query strings, fragments and raw transport exception text are omitted. Staging
results/command output use fixed failure classifications; raw URLs remain in
memory for destination validation and fetching. Catalogue JSON shape errors
also use the URL identifier. These guarantees concern importer diagnostics,
not arbitrary debug logging or tracebacks in calling applications. Live feed
comparison also uses digests in result headers and failures. HTTP failures
retain the public HTTPError type and status; staging preserves fixed safe
markup/schema messages, including missing upstream transcripts. Commit-outcome
uncertainty or post-commit callback failures retain new transcript files for
later reconciliation rather than risk deleting files referenced by a commit.
