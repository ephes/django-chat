# Production Migration Notes

These notes define the production migration work that must be completed after
host review and before any live DNS, feed, or podcast directory change. Staging
proves the self-hosted app can serve Django Chat content; it is not a
production cutover plan by itself.

The detailed feed-specific failure analysis, remaining tactical choices, and
proposed cutover plan live in
[`feed-cutover-analysis.md`](feed-cutover-analysis.md). Treat that document as
the planning checklist before the feed moves from Simplecast to the final
app-served `djangochat.com` feed.

## Current Boundary

The staging site at `https://djangochat.staging.django-cast.com` is safe for
host review because it does not change:

- the canonical `djangochat.com` DNS records
- the current Simplecast podcast feed
- Apple Podcasts, Spotify, Pocket Casts, or other directory listings
- the public Simplecast episode URLs
- Simplecast analytics, CDN behavior, or ad insertion

Do not submit the staging feed to directories or publish production cutover
instructions until the feed cutover plan is implemented and verified.

## Fixed Decisions

The production migration has these fixed decisions:

- `djangochat.com` remains the canonical site domain
- the podcast feed moves from Simplecast to this repo
- the production podcast feed is generated and served by the django-cast app at
  a stable `djangochat.com` route (not pre-rendered to a static object); media
  (audio enclosures, artwork) is served from S3/CDN
- Simplecast's native 301 RSS Feed Redirect is the primary migration lever:
  it is set on the old feed to point at the canonical `djangochat.com` feed
  before the Simplecast account is retired. (This revises the original decision
  that "Simplecast will not redirect"; see
  [`feed-cutover-analysis.md`](feed-cutover-analysis.md) for the full plan.)
- Simplecast is retired after migration, but only after the 301 redirect is
  set, verified, and given at least a four-week transition window.

The old feed URL is `https://feeds.simplecast.com/WpQaX_cs`. Because it is not
under `djangochat.com`, this repo cannot redirect it directly; the redirect is
configured inside Simplecast. The replacement podcast feed must be a
`djangochat.com` URL, likely `/episodes/feed/podcast/mp3/rss.xml` or a
friendly same-domain alias. `/episodes/feed/rss.xml` is the latest-entries
feed, not the podcast client feed.

Open production details:

- the exact canonical feed URL under `djangochat.com`
- whether old episode URLs must be preserved exactly or redirected to
  django-cast route shapes
- whether a non-Simplecast analytics or download-tracking layer is needed in
  front of media
- whether transcripts are owned/exportable and intended to be published on the
  self-hosted site
- whether sponsor handling is only baked into audio/show notes or depends on
  dynamic ad features

## Feed Continuity

Podcast clients are sensitive to feed identity. A production migration must
prove, with the live catalog loaded, that:

- the django-cast podcast feed validates
- existing item GUIDs are preserved for migrated episodes
- titles, publication dates, episode numbers, durations, explicit flags, and
  enclosure metadata match Simplecast where they need to
- artwork dimensions and podcast namespace fields are acceptable to major
  clients
- any current Simplecast `itunes:new-feed-url` value is checked before
  retirement
- `itunes:new-feed-url` behavior is understood before directory updates
- podcast directory updates are coordinated with hosts
- Apple Podcasts, Spotify, Pocket Casts, and a generic RSS client have been
  tested against the candidate feed before cutover

GUID changes are the highest-risk feed error because podcast clients may treat
old catalog episodes as new downloads.

## Database Backend And Deploy Safety

Staging uses PostgreSQL (`config.settings.production` → `django.db.backends.postgresql`,
name `django-chat`), which lives outside the rsync target, so deploys never touch
the live data. Production may instead use SQLite. If it does, the deploy must not
be allowed to overwrite the live database:

- The ops-control deploy (`just deploy-staging`) rsyncs the local working tree
  with `--delete`. A SQLite file inside the synced tree (e.g. the
  Django-default `db.sqlite3` in the project root) would be replaced by the
  deployer's local copy, or deleted. The playbook excludes `db.sqlite3*` (file
  plus WAL/SHM/journal sidecars, including any `databases/db.sqlite3`) via
  `wagtail_rsync_excludes_extra`, so a DB with that name is never shipped or
  deleted. For any other basename, place the DB under the role-excluded
  `databases/` directory so the exclusion is name-agnostic.
- The retired repo-local deploy could snapshot a live SQLite DB
  (`sqlite3 .backup`) before syncing and migrating. The ops-control playbook
  has no such step, because staging runs PostgreSQL. A SQLite-backed
  production would need it added there, and a backup target, before its first
  deploy.
- Because the DB is excluded from rsync, the first deploy does not create it; the
  app's `migrate` step (run remotely by the deploy) creates and migrates the
  SQLite file on the host on first run.

## Media And Analytics

The current staging media setup uses Django Chat-specific S3-compatible storage
and CloudFront. Production media distribution will use the same class of
S3/CDN-backed architecture; the feed itself is served by the django-cast app,
not from S3/CDN. Production still needs explicit details for:

- the final media bucket and CloudFront distribution
- the served feed's `Content-Type`, `cache-control`, and any reverse-proxy/CDN
  cache placed in front of it
- whether direct CloudFront MP3 URLs are acceptable for public enclosures
- whether a different CDN, redirect service, or analytics layer should sit in
  front of media
- cache invalidation and rollback behavior for feed artwork and MP3 files
- a replacement for the Open Graph and Twitter image address
  (`PodcastSourceMetadata.image_url`), which is on Simplecast's CDN and may stop
  working once Simplecast is retired

## URL And Domain Cutover

Production migration must preserve known public URL expectations:

- `/` should reach the show experience
- `/episodes/` should remain the episode index
- `/episodes/<slug>/` should remain the episode detail shape
- `/episodes/<slug>/transcript/` should work when a transcript exists
- any Simplecast-only paths should either redirect intentionally or remain out
  of scope by host decision

Before DNS cutover, verify canonical URLs, Open Graph URLs, RSS
auto-discovery, Wagtail `Site` configuration, `ALLOWED_HOSTS`, CSRF trusted
origins, media URLs, and admin URLs under the production hostname.

## Rollback

The safest rollback before feed/directory cutover is to leave Simplecast
unchanged. After directory updates, rollback needs a written operator path
covering:

- who can change DNS, the deployed app/feed configuration, and podcast directory
  settings
- how to return podcast directories to the previous feed if needed
- how to preserve a last known-good capture of the served feed output for
  comparison
- how to avoid changing GUIDs or enclosure URLs during rollback

## Pre-Cutover Checklist

Run this only after hosts approve a production migration:

- import the intended full catalog in the production environment
- copy production media to the final Django Chat media backend
- confirm the production app serves the final feed at the canonical route
- run strict live feed parity against the app-served production feed URL with
  `compare_django_chat_live_feed --candidate-url <production-feed-url>` on the
  production host, whose database has the copied file sizes (and
  `just compare-feed` for the fixture-backed smoke check)
- measure the catalog with `measure_django_chat_catalog --host=<production-host>`
- smoke-test `/`, `/episodes/`, `/episodes/feed/`, a representative episode
  page, a transcript page, and `/cms/` over HTTPS
- validate the podcast feed with the candidate production hostname
- test playback from a browser and at least one podcast client
- confirm host approval for directory timing and Simplecast retirement timing
- record rollback owners and exact rollback steps
