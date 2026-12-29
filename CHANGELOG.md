# Changelog

## Unreleased

- Imports keep a change that an editor saves while the import is running. An
  episode or podcast page that was published, saved as a draft or unpublished in
  that moment could be overwritten or go live again.
- Imports leave out an episode that Simplecast marks as hidden only in its
  episode list; until now it went live when the detail record did not say so.
- Audio copies refuse a text response such as an HTML error page, also when it
  came with status 200, and fetch such a file again if an earlier import stored
  it with a text content type. Until now it was published as an MP3.
- `compare_django_chat_live_feed` fails when an enclosure has no positive length
  or no copied file size is recorded for it; until now it passed with a warning.
  Run it on the site that serves the candidate feed
  (`just staging-manage compare_django_chat_live_feed --candidate-url …`).
- `prepare_django_chat_episode` shows the contributor links that are stored for a
  prepared episode, and stops when `--guest-url` names another link than the
  stored one. Until now it reported the new link although nothing changed.
- After a comment request without a usable answer, the form asks visitors to
  check whether the comment is already there before they send it again.
- The subscribe page describes the second feed as what it is: the same episodes
  with their show notes, without the audio file.

- Relock django-cast on `develop` from `66c36137` to `6546bb1e`, without a
  migration. The confirmation before an audio is deleted also names the
  episodes whose unpublished changes use it, and long file names in the lists of
  audio and video wrap.
  The player tells a broken connection from the end of an episode in Safari: it
  says so, keeps the position and goes on from there.
- The first steps work without access to our staging secrets. README and
  `docs/local-development.md` start with a clone and end at a running site
  (`just runserver-local-media`); until now they ended at `just dev`, which stops
  without those secrets. `just dev` now names the alternative.
- `just manage`, `just test` and `just test-browser` keep quoted arguments
  together, for example `just test -k "feed and artwork"`.
- The browser test for a failed comment request ignores the hidden message that
  django-cast now adds to the form.
- Relock django-cast on `develop` from `3134014e` to `66c36137`, with migrations
  `cast.0099` to `cast.0107`. The player says that a file cannot be played
  instead of loading forever, the transcript review asks before unsaved choices
  are lost, and missing image renditions or an unreachable media storage no
  longer answer with an error 500. To go back, run `manage.py migrate cast 0105`
  with the new code first, then deploy the old one with `collectstatic --clear`.
- Episode pages with comments no longer show two developer notes from the
  template to visitors.
- Phone layout: the embedded player no longer cuts off the title, the remaining
  time and the shortcuts button. A long URL in a comment no longer pushes the
  comment form and the reply link off the screen. Very long words in a title or
  a speaker name wrap, so the transcript stays readable.
- Episode filters: the date range has one blank choice instead of two, active
  date and sort filters stay visible on phones, and after a search the keyboard
  focus moves to the results instead of back to the top of the page.
- "Start at" in the share dialog also accepts `H:MM:SS`, the form the player
  shows from one hour on. Until now the link silently had no start time.
- Comment form: screen readers read the error message together with its field,
  and a failed request is explained in the form instead of an "Internal CMS
  error" alert.
- Wagtail: the show-note icon picker is reachable on a phone, and the "Icon" text
  field, which was overwritten on every save, is hidden.
- The podcast feed gets its show artwork (`itunes:image`), which podcast
  directories require. `--copy-cover-image` had set only the page's cover, not
  the artwork the feed publishes; it now fills whichever is missing. Run
  `import_django_chat_catalog --copy-cover-image` once after the deploy.
- `compare_django_chat_live_feed` fails when the candidate feed has no show
  artwork.
- Episode pages and the episode list show the duration of the audio file. An
  episode created in Wagtail had none.
- `apply_django_chat_speakers --seed-guest-voice-reference` accepts passages an
  editor has set to *No name*; until now a jingle blocked the voice reference.
- Update sqlparse to 0.6.1 (CVE-2026-112307).
- Update django-ninja to 1.7.3 (GHSA-8824-xgqv-rgm4, GHSA-3xhw-3fh7-p6fv) and
  urllib3 to 2.8.1 (CVE-2026-141412, CVE-2026-141413, CVE-2026-141414,
  CVE-2026-141415).
- Dependencies updated.
- The test for the feed's show artwork no longer fails when the whole suite runs;
  an earlier test had left its feed in the cache.
- The test suite is faster: test modules share one import of the sample catalog
  (`sample_catalog` fixtures, `docs/local-development.md`).
- Tests of download limits, special files and the player's closing animation no
  longer depend on how busy the machine is.
- The browser test for the transcript's loading state no longer fails now and
  then; it holds the response until it has seen the state.
- The new-episode guide also finds episodes that were imported but have no
  contributors or transcript yet, and warns that the first show-note link is
  not always the guest's (`docs/new-episode.md`).
- Deploys no longer rebuild the search index; a daily timer does. Saved pages are
  still found at once. After an update of django-cast or Wagtail whose release
  notes ask for `update_index`, start `django-chat-search-index.service` once
  (`docs/deployment.md`, "Search Index").
- Imports skip episodes that Simplecast marks as hidden and name them
  (`episodes_hidden`); until now they went live. An episode imported before it
  was hidden stays unchanged, and the command names it as still public, so that
  an editor can unpublish it in Wagtail.
- Update django-cast on develop from `5b609cfe` to `3134014e` (0.2.71). It is
  restructured inside; pages, feeds and the API stay the same. A feed whose
  podcast is deleted while it is being built answers 404 instead of 500. No
  database migration is needed.
- Production settings write every request that fails with HTTP 500 to the
  service's journal. Until now such errors were logged nowhere. The entry has
  the path without the query string, the exception class and the code lines;
  exception messages are left out and tokens in the path are masked, because
  they can contain form input, database rows or a password reset link.
- `import_django_chat_catalog` no longer publishes a new episode without its
  Simplecast detail record, which gave it a provisional address or no show
  notes. It names these episodes (`episodes_skipped`); the next run adds them.
- Feeds no longer join the words before and after a line break, and `<pre>`
  blocks keep their lines (site feed here, podcast feed through django-cast).
- `--copy-audio` keeps an audio title and subtitle changed in Wagtail.
- `--copy-cover-image` also adds the cover to an open draft of the podcast page.
  Publishing the draft removed the cover again.
- One malformed link in the show notes, such as `https://[example].org`, no
  longer stops the whole import; the link keeps only its text. A malformed menu,
  social or app link is left out instead of counting as a failed request.
- A show-note heading that is a link keeps its link. It is stored as text
  without an icon, because the heading block has no link.
- Update django-cast on develop from `b55e2c98` to `5b609cfe` (0.2.71). Besides
  the feed text above, a control character in one episode no longer breaks the
  whole feed, "Generate again" transcribes again instead of returning the old
  text, deleting a contributor no longer breaks older episode revisions, and
  the audio search finds tags and subtitles after one `update_index` run. No
  database migration is needed.
- Keep stored data when Simplecast fails during an import. A missing episode
  list or detail record no longer gives known episodes a new address, empties
  their source metadata or copies their audio again, and a failed podcast,
  site or distribution-channel request no longer deletes the menu, social and
  app links. `import_django_chat_catalog` stops when the episode list is
  incomplete and names the episodes it left unchanged (`episodes_kept`);
  `import_django_chat_new_episodes` stops on any of these failures.
- Imports leave a podcast page that was saved in Wagtail unchanged, as they
  already do for episode pages; only the automatic episode numbering still runs.
- `repair_django_chat_show_notes` no longer overwrites episodes that were saved
  in Wagtail. It lists the ones that differ from the source, and it reports 0
  changes right after an import instead of counting the two storage forms of a
  link list as a difference.
- Allow the next audio or video upload as soon as the previous one has
  finished. Production settings now use a lock file (`upload-locks` in the
  cache directory); before, the same person was refused for up to two hours.
- `--copy-audio` keeps an MP3 that an editor replaced in the imported audio,
  including the audio's title, instead of restoring the source file.
- `prepare_django_chat_episode` refuses an episode with an unpublished draft.
  Publishing such a draft removed the assigned guest and hosts again.
- Drop the admin path from the default `WAGTAILADMIN_BASE_URL`, so links in
  Wagtail notification mails no longer contain `/cms/` twice. A deployment that
  sets `DJANGO_CHAT_WAGTAIL_ADMIN_BASE_URL` must drop the path there too.
- Update django-cast on develop from `ba808d1c` to `b55e2c98` (0.2.71).
  A file-less audio probe in the editor API no longer causes HTTP 429 on
  the next upload. Editors with permission to add contributors can now
  create them by slug through the API. No database migration is needed.

- Update django-cast from `f6506c88` to `ba808d1c` (both 0.2.71). The editor
  and legacy video upload endpoints now handle files spooled to disk without
  returning HTTP 500. No database migration is needed.
- Update django-cast to the develop commit `f6506c88` (0.2.71, from 0.2.69):
  a guest whom diarization splits over several labels is now named from the
  dominant label, and the transcript editor's passage review has a *Without a
  speaker* filter. It brings cast migrations 0097 and 0098, Django 6.1.4 and
  Wagtail 8.1.1 (security releases).
- Add a step-by-step guide for bringing a new episode onto staging
  (`docs/new-episode.md`) with three management commands and staging recipes:
  `import_django_chat_new_episodes` imports the newest episodes only when they
  match the given RSS GUIDs (`just staging-import-episodes`, `--apply` backs up
  the database first); `prepare_django_chat_episode` assigns the guest (name
  from the title, link from the show notes), Will Vincent and Carlton Gibson
  and enables diarization; `apply_django_chat_speakers` publishes the speaker
  names, reports passages without a speaker and the Wagtail review address, and
  with `--seed-guest-voice-reference` seeds the guest's voice reference once
  none is left. `just staging-manage` runs any management command in the
  deployed staging app; `just staging-transcribe` transcribes an episode in a
  transient systemd unit and applies the names.
- Pin Python 3.15.3 (from 3.15.2) for local development, CI and deployment;
  the minimum stays 3.15.2 and the lock is unchanged. CI installs 3.15.3 from
  uv's download catalog at a fixed astral-sh/uv commit, since no uv release
  lists it yet.
- Resolve the Django Chat podcast in one place (`django_chat/core/podcast.py`)
  as the public page with the configured slug under the current site's root
  page, instead of looking it up by slug alone. The episode list, episode
  pages, feed page, embed player, sponsor page and the header's menu and
  social links all use it, so a page with the same slug elsewhere in the tree
  can no longer supply the header links.
- Cut the episode list from 36 to 12 database queries per page on staging:
  episode numbers and durations are joined in, the podcast metadata is loaded
  once per request, and menu, social and distribution links come from one prefetch
  (episode pages also save one link query).

- Fetch the Simplecast episode details of a catalog import six at a time
  instead of one after another; the result is unchanged and a full catalog
  fetch drops from about 146 to about 30 seconds.
- Remove five unused helpers (three show-note parsing helpers and the
  spam-filter `unreadable_transcript_ids`/`collect_transcript_lines`).
- Remove the failed-login throttle on the Django admin, Wagtail admin and
  Wagtail front-end (`/_util/login/`) logins again, together with its
  `admin_login_throttle` cache, the `ExpiringFileBasedCache` backend, the
  `DJANGO_ADMIN_LOGIN_*_RATE` settings and the `filelock` dependency. Admin
  accounts rely on long, randomly generated passwords instead; failed logins
  no longer get `429`. The `admin-login-throttle/` directory and
  `admin-login-throttle.lock` under `DJANGO_CACHE_LOCATION` on staging are no
  longer used and can be deleted.
- Restrict django-cast's API to session authentication, so HTTP Basic
  credentials no longer check passwords outside the login forms, and require
  Django's standard password validators (12 characters minimum) for new
  passwords.
- Upgrade Wagtail 8.0.1 to 8.1 (range `>=8.1,<8.2`) and relock django-cast
  develop from `b594f805` to `e0c632ad` (release 0.2.68 plus the 0.2.69
  version bump), the revision homepage and python-podcast run.
  draftjs-exporter moves to 7.3.1 and soupsieve to 4.1.1 (django-cast's new
  floor). django-cast adds migrations `cast.0091` to `cast.0094`. The comment
  template override posts django-cast's comment revision token, which author
  edits now require. The sample and catalog importer records the copied
  file's name with its size, and `cache_django_chat_audio_sizes` binds the
  sizes of existing audio files. `just deploy-staging` checks for ops-control's
  `django_chat` service instead of the removed playbook.
- Unwind newly saved cover objects when catalog metadata or commit fails;
  require an outermost transaction for imports with artwork and retain existing
  covers. Admit covers before persistence under 20 MiB, 16 million pixels, and
  a single-frame limit.
- Refuse conflicting episode matching keys, GUIDs, IDs, and slug fallbacks.
  Deduplicate Simplecast detail/list copies by ID and require one-to-one,
  unambiguous RSS matches, with detail payload precedence. Refuse merged
  records that share one matching key (for example GUID-less RSS items with a
  repeated episode number), refuse a slug held by another podcast's episode,
  and update only the metadata row the identity check resolved.
- Keep a Simplecast GUID known from a list copy when the preferred detail copy
  of the same ID omits it, so the episode still matches its RSS item.
- Serialize PostgreSQL first-import tree writes on the existing parent page,
  reloading its state after locking and fetching covers before the reservation.
- Bound regular fixture reads to 16 MiB, JSON depth to 64, and JSON structural
  punctuation to 200,000 tokens; refuse special files, symlinks, and duplicate
  JSON members before import effects.
