# Add a new episode to staging

Step-by-step guide for bringing a newly published Django Chat episode onto
staging: episode page, audio, guest, transcript with speaker names. Django
Chat has no production, so staging is the site to keep right.

Steps marked **Check** need a person: they are editorial decisions or reviews
that no command can make reliably.

## Before you start

- A checkout of this repository in a directory named `django-chat`, with the
  private ops-control checkout next to it (or set `OPS_CONTROL_DIR`). The
  database backup runs from ops-control and needs its SOPS key.
- SSH access as `root` to `staging.wersdoerfer.de` (override with
  `DJANGO_CHAT_STAGING_SSH`).
- Run every command from the `django-chat` checkout. `just staging-manage`
  runs a management command in the deployed staging app as the `django-chat`
  user with the app's environment; the commands below use it.

## 1. Find the new episodes

Compare the newest GUIDs of the source feed and the staging feed:

```bash
curl -s https://feeds.simplecast.com/WpQaX_cs | grep -o '<guid[^>]*>[^<]*' | head -3
curl -s "https://djangochat.staging.django-cast.com/episodes/feed/podcast/mp3/rss.xml?nocache=$(date +%s)" \
  | grep -o '<guid[^>]*>[^<]*' | head -3
```

Then the newest entries of the Simplecast catalog, which supplies the show
notes:

```bash
curl -s 'https://api.simplecast.com/podcasts/19d48b52-7d9d-4294-8dbf-7f2739ba2e91/episodes?private=false&sort=latest&status=published' \
  | python3 -c 'import json, sys; [print(e["guid"], e["title"]) for e in json.load(sys.stdin)["collection"][:3]]'
```

The GUIDs at the top of the source feed that staging lacks are the new
episodes. The lists stop after three entries; if all three are missing on
staging, raise the numbers (`head -6`, `[:6]`) until the source list reaches
the first GUID staging has, so the import covers every missing episode. The
catalog request returns the newest 100 episodes; a staging site more than 100
episodes behind is a full catalog refresh, not a new-episode import (see
`import_django_chat_catalog` in [Deployment](deployment.md)). **Check:** they are also the newest entries of the Simplecast
catalog, in the same order. If the two sources disagree, wait and look again
later; do not import. The import only takes the newest consecutive entries;
check older gaps by GUID in Wagtail instead.

An episode that staging already has can still be unfinished: the import brings
no contributors and no transcript. Also run the script in
[step 7](#7-verify). For each episode it lists without transcript URLs,
continue with step 3.

## 2. Import episode and audio

Plan first, then import. Pass `--guid` once per new episode.

```bash
just staging-import-episodes --guid 6a7ecb4d-d7a1-4450-bc58-18e49e3ff079
just staging-import-episodes --guid 6a7ecb4d-d7a1-4450-bc58-18e49e3ff079 --apply
```

The plan prints GUID and title of each episode and the import plan; nothing is
written. `--apply` first takes a staging database backup through ops-control
(`just backup-django-chat-staging-db`), then imports the episode with its show
notes and copies the MP3. Both stop if the newest feed entries are not exactly
the given GUIDs, a Simplecast detail record is missing, or a Simplecast
request for the podcast, its site or its distribution channels failed. Wait a
few minutes and run the command again. An episode that is hidden in Simplecast
is named and not imported; the others are. Its GUID still has to be passed while
it is among the newest entries, and it stays missing on staging. The import does
not change a podcast page that was saved in Wagtail.

**Check:** the titles in the plan are the episodes you expect.

Run steps 3 to 7 for every episode the import created.

## 3. Assign guest and hosts

```bash
just staging-manage prepare_django_chat_episode <slug-or-page-id>
```

The slug is the last part of the episode URL on staging, for example
`from-beginner-to-working-group-member-stephanie-goulet`. The plan prints the
Wagtail page ID (use it from here on), the guest name taken from the title
(`Topic - Guest Name`), all show-note links, and the contributors it would
assign: the guest with their website, then Will Vincent and Carlton Gibson
with the links of their latest episode. It also turns diarization on for the
audio.

**Check:** spelling of the guest's name and the guest's link. A new guest
gets the first show-note link. That is often their own site, but it can be
anything: for episode 212 it was a donation page. If it is not the guest's,
pass the right one with `--guest-url`, for example their profile further down
the list. Then apply:

```bash
just staging-manage prepare_django_chat_episode <page-id> --apply
# or, when the defaults are wrong:
just staging-manage prepare_django_chat_episode <page-id> \
  --guest-name "Jane Doe" --guest-url https://jane.example/ --apply
```

A guest who was on the show before is reused with their existing record and
link, and their voice reference lets Voxhelm recognise them. If the episode
already has its contributors, the command shows the links stored there and stops
when `--guest-url` names another one; change it in Wagtail (episode page >
Contributors). The command
handles one guest; for two guests assign the contributors in Wagtail
(episode page > Contributors) and see
[Two (or more) guests](contributors-and-diarization.md#two-or-more-guests).
It refuses to touch an episode that already has other contributors, and one
with an unpublished draft: publishing that draft later would remove the guest
and the hosts again. Publish or discard the draft in Wagtail first.

## 4. Transcribe and name the speakers

```bash
just staging-transcribe <page-id>
```

This starts `generate_transcripts` for the episode in a transient systemd
unit on staging (it sends the voice references of the assigned
contributors to Voxhelm), waits for it (about six minutes for a 70-minute
episode), prints the end of its log, and then applies the speaker names with
`apply_django_chat_speakers`. If the command or SSH is interrupted, the run
continues on staging; run the same command again to wait for it.

The report lists the passages per speaker, the passages without a speaker,
the diarization labels, and the Wagtail address for the review. Confident
voice matches name the hosts. A guest without a voice reference is named
from the diarization label that holds most of the speech no host is tied to
(django-cast's guest rule). Short passages, interjections and turn changes
stay without a speaker. The label lines show Voxhelm's voice match, so a
guest without a voice reference appears there as "no known speaker" even
when the passage counts above already carry the guest's name.

## 5. Review the passages without a speaker

**Check.** Open the address the report prints, on
`https://djangochat.staging.django-cast.com` (Wagtail admin > Transcripts >
the episode's transcript > *Passages to check*). The filter
*Without a speaker* lists every passage that has no name yet. For each one,
read it with its neighbours on the transcript page and pick the speaker in
*Resolution*; save each page of 50. Episode 211 had 97 such passages, episode
212 had 18, most of them one-liners such as "Yeah." or "Hi.", and halves of
sentences split at a turn change.

Do not skip this step: the episode's transcript page groups consecutive
passages under one speaker heading, so a passage without a name appears under
the previous speaker. That is how the guest's first answer in episode 211
appeared under Will Vincent.

For a passage that belongs to none of the contributors, such as a jingle or a
quoted clip, choose *No name*. Step 6 accepts it, and the report counts it as
"set to No name in the review". It stays in the *Without a speaker* list.

Then read the transcript page
(`/episodes/<slug>/transcript/`) from the start, and look closely at
the places where the speaker changes most often:

- the sponsor read and the greeting ("Hi, welcome to another episode of
  Django Chat. I'm Will Vincent with Carlton Gibson."),
- the guest's first answers,
- the questions the hosts hand over by name ("Carlton, what do you think?"),
- the book and project picks and the outro ("we'll see everyone next time",
  usually Will).

A passage under the wrong name is corrected the same way: filter
*All passages*, find it by its time, choose the right speaker. The automatic
guest rule can put a host's half-sentence under the guest where a segment
straddles a turn change. In episode 212 that happened four times, each time in
a passage of at most three seconds next to a host's.

Your choices are stored as decisions next to Voxhelm's untouched suggestions,
and the public transcript files are rewritten from both on every save. A wrong
choice is undone by setting the passage back to *As suggested*, so no copy of
the transcript files is needed before the review.

## 6. Finish: check for gaps and seed the guest's voice reference

```bash
just staging-manage apply_django_chat_speakers <page-id> --seed-guest-voice-reference
```

This applies the names again, refuses while any passage is without a speaker
(except those set to *No name*), and gives a new guest an approved 30-second voice reference from the first
uninterrupted stretch of their speech in which no other speaker's voice scores
above 0.3. With it, Voxhelm recognises the guest in a later episode. On
staging the reference rests on the owner's standing decision of 2026-11-13 to
seed every guest from the public episode audio; it is not consent obtained
from the guest. If the owner withdraws that decision for a guest, set their
reference to *disabled* in Wagtail (Snippets > Contributors). A guest who
has any voice reference, also a disabled one, gets no new one from this
command.

## 7. Verify

```bash
feed="https://djangochat.staging.django-cast.com/episodes/feed/podcast/mp3/rss.xml?nocache=$(date +%s)"
# The number is how many new episodes to show; raise it for a larger import.
curl -s "$feed" | python3 -c '
import sys, xml.etree.ElementTree as ET
for item in list(ET.parse(sys.stdin).getroot().iter("item"))[: int(sys.argv[1])]:
    print(item.findtext("guid"), item.findtext("title"))
    for element in item:
        if element.tag.endswith("}transcript"):
            print("  ", element.get("type"), element.get("url"))
' 3
```

- The item of each new episode lists two `podcast:transcript` entries
  (WebVTT and JSON); with several new episodes, look at each item, not only
  the newest. Both URLs answer 200 and carry the three names:
  `curl -s '<vtt-url>' | grep -o '<v [^>]*>' | sort | uniq -c`.
- The episode page shows the guest and both hosts, the player, the show notes
  and the link to the transcript.
- Feed count, publication date, number, duration and MP3 enclosure match the
  source. The staging feed may lack only the episodes the import named as hidden
  in Simplecast; any other gap is an error. The full catalog checks are in the
  private ops-control repository, `docs/DJANGO_CHAT.md`, section *Sync the staging episode catalog*.

The staging feed is cached for up to five minutes; the throwaway query string
above bypasses that.

## Background

- The commands live in `django_chat/imports/management/commands/`:
  `import_django_chat_new_episodes`, `prepare_django_chat_episode` and
  `apply_django_chat_speakers`. Each prints a plan or report; only `--apply`
  (import, prepare) or the speaker application itself writes.
- Speaker heuristics, diarization details and older manual procedures are in
  [Contributors & diarization](contributors-and-diarization.md).
- Episode 211 (2026-12-15): the guest was split over four diarization labels,
  so the guest rule of the deployed django-cast (exactly one unmatched label)
  named nobody. The largest label was named by hand, the 97 passages on the
  small labels and the uncertain host passages stayed without a name and
  showed under the previous speaker on the transcript page. django-cast now
  names the dominant label (at least 80 % of the unmatched speech), and the
  *Without a speaker* filter lists the rest.
