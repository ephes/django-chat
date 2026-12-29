# Django Chat

This repository contains the self-hosted Django Chat site scaffold. The site is
built with Django, Wagtail, and django-cast, using Python Podcast only as a
structural reference for local development ergonomics.

Current status: runnable local scaffold with development tooling, source
parsers, idempotent sample and full-catalog import commands, opt-in streaming
audio copy, a Django Chat-branded browsing experience for imported episodes,
feed comparison and catalog measurement tooling, a staging deployment through
ops-control, and host review docs for staging. Staging is live
at `https://djangochat.staging.django-cast.com` with full-catalog metadata,
copied audio for all live imported episodes, generated RSS routes, Wagtail
admin at `https://djangochat.staging.django-cast.com/cms/`, and a
Voxhelm-generated transcript demo at `/episodes/preview/transcript/`. GitHub Actions CI
(`.github/workflows/ci.yml`) runs `just check`, a from-scratch `migrate` on
PostgreSQL 17 and SQLite, a `pip-audit` of the lock, the full Chromium browser suite, and a strict rendered-docs
build when started manually (`workflow_dispatch`; it does not run on push). No production deployment has been performed. The planning source of truth is
[`2026-04-18_django-chat_research.md`](2026-04-18_django-chat_research.md).

## Local Development

You need [git](https://git-scm.com/), [just](https://just.systems/) and
[uv](https://docs.astral.sh/uv/) 0.14.0 or newer. uv downloads the pinned
Python 3.15.3 itself; for an older uv see
[`docs/local-development.md`](docs/local-development.md). Django Chat is a site,
not a package: `django-chat` on PyPI is an unrelated project.

From nothing to a running site with eight sample episodes:

```sh
git clone https://github.com/ephes/django-chat.git
cd django-chat
just install
just manage migrate
just manage import_django_chat_sample
just manage createsuperuser
just runserver-local-media
```

Open `http://localhost:8000/episodes/` for the episode list and
`http://localhost:8000/cms/` for the Wagtail admin. Until something is imported,
`/episodes/` answers 404. The import needs no network and copies no audio, so
episode pages say "Audio copy pending."; `--copy-audio` (below) adds the player.
If port 8000 is taken, pass another one: `just runserver-local-media 8001`.

The sections below explain the single commands. See
[`docs/local-development.md`](docs/local-development.md) for the full local
workflow, environment file expectations, tooling commands, and hook setup.

The dependency lock uses Django 6.1.4 and Wagtail 8.1.1, both with official
Python 3.15 support. See the compatibility notes in the local development
guide before changing the interpreter.

Frontend conventions — cascade-layer order, token naming, class naming, JS
hooks, and Safari 16 `color-mix()` fallbacks — are documented in
[`docs/css-architecture.md`](docs/css-architecture.md).

The `docs/` tree renders as a documentation site with [Zensical](https://zensical.org).
Serve it locally with `just docs` (defaults to `localhost:8000`; pass a port,
e.g. `just docs 8001`), or build a static copy into `site/` with `just docs-build`.
Run the CI documentation gate in temporary storage with `just docs-check`.

Install dependencies:

```sh
just install
```

Run Django checks:

```sh
just manage check
```

Create or update the local SQLite database before using the Wagtail admin:

```sh
just manage migrate
```

Run tests:

```sh
just test
```

Imports enforce bounded local fixtures, unambiguous episode identities, and
cover admission/rollback boundaries; see [import security](docs/import-security.md).
Source fixture capture uses bounded responses and stages a complete corpus before
publication; see the [fixture refresh guarantees](docs/local-development.md#source-data-fixtures).

Import the local fixture-backed podcast/episode sample:

```sh
just manage import_django_chat_sample
```

Copy audio for that same small sample into the configured media storage:

```sh
just manage import_django_chat_sample --copy-audio
```

Run a safe limited live-catalog import from the public RSS/Simplecast sources:

```sh
just manage import_django_chat_catalog --max-episodes 3
```

Plan the live catalog without keeping database changes:

```sh
just manage import_django_chat_catalog --dry-run --max-episodes 3
```

Copying full-catalog audio is opt-in and can transfer about 11 GB:

```sh
just manage import_django_chat_catalog --copy-cover-image --copy-audio
```

Compare the generated local django-cast podcast feed for the imported sample
against the committed Simplecast RSS fixture:

```sh
just compare-feed
```

Run strict live feed parity for the production cutover: compare the live
Simplecast feed against a candidate self-hosted feed URL (the app-served
django-cast feed route on staging, and on `djangochat.com` once it is
self-hosted). Both feeds are fetched through
the import SSRF guard; the command exits non-zero on any subscriber-affecting
regression:

```sh
just staging-manage compare_django_chat_live_feed --candidate-url https://djangochat.staging.django-cast.com/episodes/feed/podcast/mp3/rss.xml
```

It runs on the site that serves the candidate feed, because it checks the
enclosure lengths against the file sizes recorded there. `just compare-live-feed`
runs the same check against the local database.

Measure generated feed timing/item count and episode-list timing/query count
after importing data:

```sh
just manage measure_django_chat_catalog
```

Import django-cast transcript artifacts from the current staging system (needs
the staging secrets, like `just dev` below):

```sh
just import-staging-transcripts
```

Limit that to one episode with `--slug django-tasks-jake-howard`. This reads
the staging Podlove player API and writes local Podlove JSON, WebVTT, and DOTe
transcript files into the same S3/CloudFront media backend used by `just dev`;
it does not import Simplecast transcript HTML. Use this `just` recipe rather
than the lower-level `just manage import_django_chat_staging_transcripts`
command for normal local review, because the recipe supplies the staging media
storage environment.

When S3 media storage is enabled, the django-cast `cast_public_transcripts`
storage alias is also pointed at the same durable S3 bucket/media host. Public
transcript artifacts stay in public media storage and no longer rely on the
private-media compatibility fallback. Django Chat also configures
`cast_voice_references` to the same bucket/keyspace without the public media
host, so private known-speaker sidecars and voice-reference clips remain durable
through django-cast storage migrations.

Run all local quality checks:

```sh
just check
```

Run the local development server with media files on your disk:

```sh
just runserver-local-media
```

Maintainers with access to the staging secrets can use the staging S3/CloudFront
media backend instead (needs `sops`, `yq` and an ops-control checkout):

```sh
just dev
```

After importing the sample, open `http://localhost:8000/episodes/` to browse
the sample episode index. `http://localhost:8000/` redirects to `/episodes/`,
and imported episode detail pages keep the current public shape
`/episodes/<slug>/`.

The default Django settings module for `manage.py` is
`config.settings.local`. Local and test settings use SQLite so the scaffold can
run without PostgreSQL or other services.

## Deployment

Django Chat deploys through the private ops-control repository, like the other
Wagtail sites; this repository carries no Ansible. Deploy staging from this
checkout (named `django-chat`, with ops-control next to it or at
`OPS_CONTROL_DIR`):

```sh
just deploy-staging   # runs `just deploy-one django-chat staging` in ops-control
```

Production is not set up. Details are in
[`docs/deployment.md`](docs/deployment.md), with the security and ownership
boundary in
[`docs/operations-boundary.md`](docs/operations-boundary.md).

## Host Review

The host review workflow is documented in
[`docs/host-review-guide.md`](docs/host-review-guide.md), and known differences
between staging, Simplecast, and a future production migration are documented in
[`docs/staging-differences.md`](docs/staging-differences.md). Production
migration risks and cutover decisions are tracked separately in
[`docs/production-migration-notes.md`](docs/production-migration-notes.md),
with feed-specific failure modes and the proposed feed cutover plan in
[`docs/feed-cutover-analysis.md`](docs/feed-cutover-analysis.md).

Current staging smoke review uses:

- Site: `https://djangochat.staging.django-cast.com/`
- Wagtail admin: `https://djangochat.staging.django-cast.com/cms/`

The initial host-review admin credential is a staging-only bootstrap secret
kept outside the repository and outside repo-managed SOPS files. Share or
rotate it only through the agreed secure channel.

For the current shipped/open-work picture and the next-action target, see
[`docs/implementation-status.md`](docs/implementation-status.md).

To bring a newly published episode onto staging (import, guest, transcript
with speaker names), follow [`docs/new-episode.md`](docs/new-episode.md).

Episode contributor snippets and the diarized transcript speaker-label workflow
(including the django-cast development source, migrations, Wagtail editor steps,
and staging verification) are documented in
[`docs/contributors-and-diarization.md`](docs/contributors-and-diarization.md).

## Scope

This slice includes a small fixture-backed database/page import, a live
full-catalog metadata import path, opt-in streaming catalog audio copy, basic
Django Chat django-cast templates, imported menu/social/distribution link
rendering on the episode overview, local URL compatibility for `/`,
`/episodes/`, and `/episodes/<slug>/`, a branded RSS-discovery page at
`/episodes/feed/` with page-head RSS auto-discovery links, a local
smoke-level feed comparison for the
imported sample, catalog performance measurement tooling, and the staging
deployment shortcut.

It does not include full-catalog transcript conversion, a verified production
feed-parity run, real production deployment, production DNS changes, podcast
directory updates, Simplecast retirement, or production URL redirects. Full-catalog audio has been copied into staging and
is reachable through the public media host, so internal review can inspect the
deployed site/CMS, Wagtail-triggered transcript generation, and end-to-end
playback before the full host-review gate.

Do not commit decrypted Django secret keys, database passwords, S3 credentials,
Sentry DSNs, Mailgun keys, admin passwords, age private keys, real MP3s, large
fixtures, or Python Podcast-specific deployment details.
