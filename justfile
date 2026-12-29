# Local commands for the Django Chat scaffold.

# Deployments run from the private ops-control repository; by default a
# checkout next to this one.
OPS_CONTROL_DIR := env_var_or_default("OPS_CONTROL_DIR", "../ops-control")
DJANGO_CHAT_STAGING_SECRET_FILE := env_var_or_default("DJANGO_CHAT_STAGING_SECRET_FILE", OPS_CONTROL_DIR / "secrets/staging/django-chat.yml")
SLOPSCOPE_SPEC := env_var_or_default("SLOPSCOPE_SPEC", "slopscope")
DJANGO_CHAT_STAGING_SSH := env_var_or_default("DJANGO_CHAT_STAGING_SSH", "root@staging.wersdoerfer.de")

default:
    @just --list

install:
    uv sync

lint:
    uv run ruff check .

format:
    uv run ruff check --fix .
    uv run ruff format .

format-check:
    uv run ruff format --check .

typecheck:
    uv run ty check config django_chat manage.py

check:
    just lint
    just format-check
    just typecheck
    just test

loc:
    @uv run --no-project --prerelease allow --with "{{SLOPSCOPE_SPEC}}" --with rich slopscope .

# Serve the rendered documentation site. Example: just docs 8001
docs port="8000":
    uv run zensical serve --dev-addr "localhost:{{port}}"

# Build the rendered documentation site into site/.
docs-build:
    uv run zensical build

docs-check:
    uv run --locked python scripts/check_docs.py

# Run a manage.py command. Example: just manage createsuperuser
[positional-arguments]
manage *ARGS:
    uv run python manage.py "$@"

compare-feed *ARGS:
    uv run python manage.py compare_django_chat_sample_feed {{ARGS}}

# It fails without the copied file sizes of the candidate site; run it there with
# just staging-manage compare_django_chat_live_feed --candidate-url https://…/rss.xml
# Strict live feed parity: live Simplecast feed against a self-hosted candidate.
compare-live-feed *ARGS:
    uv run python manage.py compare_django_chat_live_feed {{ARGS}}

import-staging-transcripts *ARGS:
    just manage-staging-media import_django_chat_staging_transcripts {{ARGS}}

deploy-static-check *ARGS:
    uv run python manage.py check_django_chat_static_assets {{ARGS}}

# ops-control rsyncs $PROJECTS_ROOT/django-chat, so this checkout must be named
# django-chat; its parent becomes PROJECTS_ROOT. ops-control deploys it with
# pyinfra. Production is not set up.
# Deploy staging through ops-control (just deploy-one django-chat staging).
deploy-staging: deploy-static-check
    #!/usr/bin/env bash
    set -euo pipefail
    source_dir="{{justfile_directory()}}"
    if [[ "$(basename "$source_dir")" != "django-chat" ]]; then
        echo "ops-control deploys \$PROJECTS_ROOT/django-chat; this checkout is $source_dir" >&2
        exit 1
    fi
    ops_control="{{absolute_path(OPS_CONTROL_DIR)}}"
    if ! grep -q '^  django_chat:' "$ops_control/services-metadata.yml" 2>/dev/null; then
        echo "No ops-control checkout with the django_chat service at $ops_control (set OPS_CONTROL_DIR)" >&2
        exit 1
    fi
    cd "$ops_control"
    PROJECTS_ROOT="$(dirname "$source_dir")" just deploy-one django-chat staging

# Run the tests. Example: just test -k "feed and artwork"
[positional-arguments]
test *ARGS:
    uv run pytest "$@"

# Run the browser tests (needs `uv run playwright install chromium` once).
[positional-arguments]
test-browser *ARGS:
    DJANGO_CHAT_BROWSER_TESTS=1 uv run pytest django_chat/core/tests/test_browser_js.py "$@"

# Run the server with the staging media backend (needs the staging secrets).
dev *ARGS:
    just runserver-staging-media {{ARGS}}

runserver *ARGS:
    just dev {{ARGS}}

# Run the server with media files on this machine; needs no secrets.
runserver-local-media *ARGS:
    uv run python manage.py runserver {{ARGS}}

manage-staging-media *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail

    secret_file="{{DJANGO_CHAT_STAGING_SECRET_FILE}}"
    if [[ ! -f "$secret_file" ]]; then
        echo "Missing staging secret file: $secret_file" >&2
        echo "Without access to it, run the site with: just runserver-local-media" >&2
        exit 1
    fi
    command -v sops >/dev/null || {
        echo "Missing required command: sops" >&2
        exit 1
    }
    command -v yq >/dev/null || {
        echo "Missing required command: yq" >&2
        exit 1
    }

    require_secret() {
        local key="$1"
        local value
        value="$(printf '%s' "$secrets" | yq -r ".${key} // \"\"")"
        if [[ -z "$value" || "$value" == "null" ]]; then
            echo "Missing required key '${key}' in $secret_file" >&2
            exit 1
        fi
        printf '%s' "$value"
    }

    secrets="$(SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}" sops --decrypt "$secret_file")"
    cloudfront_domain="$(require_secret cloudfront_domain)"

    export DJANGO_CHAT_MEDIA_STORAGE_BACKEND=s3
    export DJANGO_CHAT_S3_ACCESS_KEY_ID="$(require_secret django_aws_access_key_id)"
    export DJANGO_CHAT_S3_SECRET_ACCESS_KEY="$(require_secret django_aws_secret_access_key)"
    export DJANGO_CHAT_S3_STORAGE_BUCKET_NAME="$(require_secret django_aws_storage_bucket_name)"
    export DJANGO_CHAT_S3_CUSTOM_DOMAIN="$cloudfront_domain"
    export DJANGO_CHAT_MEDIA_URL="https://${cloudfront_domain}/"

    uv run python manage.py {{ARGS}}

runserver-staging-media *ARGS:
    just manage-staging-media runserver {{ARGS}}

# New-episode workflow on staging: docs/new-episode.md.
# Run manage.py in the deployed staging app. Example: just staging-manage showmigrations cast
[positional-arguments]
staging-manage *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail
    {
        printf 'set --'
        printf ' %q' "$@"
        printf '\n'
        cat <<'REMOTE'
    exec sudo -u django-chat bash -ec '
        cd /home/django-chat/site
        set -a; . ./.env; set +a
        export DJANGO_SETTINGS_MODULE=config.settings.production
        exec .venv/bin/python manage.py "$@"
    ' bash "$@"
    REMOTE
    } | ssh -o BatchMode=yes "{{DJANGO_CHAT_STAGING_SSH}}" bash -s

# Import new staging episodes: --guid <rss-guid> shows the plan; --apply backs up the DB and imports.
[positional-arguments]
staging-import-episodes *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail
    for arg in "$@"; do
        if [[ "$arg" == "--apply" ]]; then
            ops_control="{{absolute_path(OPS_CONTROL_DIR)}}"
            if [[ ! -f "$ops_control/justfile" ]]; then
                echo "No ops-control checkout at $ops_control (set OPS_CONTROL_DIR)" >&2
                exit 1
            fi
            (cd "$ops_control" && just backup-django-chat-staging-db)
            break
        fi
    done
    "{{just_executable()}}" -f "{{justfile()}}" staging-manage import_django_chat_new_episodes "$@"

# Transcribe a staging episode (Wagtail page ID), wait, then apply the speaker names.
[positional-arguments]
staging-transcribe EPISODE_ID:
    #!/usr/bin/env bash
    set -euo pipefail
    [[ "$1" =~ ^[0-9]+$ ]] || { echo "EPISODE_ID must be the episode's Wagtail page ID" >&2; exit 2; }
    unit="django-chat-transcript-$1"
    remote() { ssh -o BatchMode=yes "{{DJANGO_CHAT_STAGING_SSH}}" "$@"; }
    # The transient unit keeps running (and, when done, stays loaded) if this
    # command or SSH is interrupted; rerunning this recipe then waits for that
    # run instead of starting a second one.
    current="$(remote systemctl show -p ActiveState --value "$unit")"
    if [[ "$current" != active && "$current" != activating ]]; then
        remote bash -s -- "$1" <<'REMOTE'
    set -euo pipefail
    unit="django-chat-transcript-$1"
    systemctl stop "$unit" 2>/dev/null || true
    systemctl reset-failed "$unit" 2>/dev/null || true
    systemd-run --unit="$unit" --uid=django-chat --gid=django-chat \
        --working-directory=/home/django-chat/site --property=RemainAfterExit=yes \
        /bin/bash -ec 'set -a; . ./.env; set +a
            export DJANGO_SETTINGS_MODULE=config.settings.production CAST_VOXHELM_POLL_TIMEOUT=7200
            exec .venv/bin/python manage.py generate_transcripts --episode-id "$1"' bash "$1"
    REMOTE
        echo "Started $unit. A 70-minute episode takes about six minutes."
    else
        echo "$unit exists already ($current); waiting for it."
    fi
    # Wait for a terminal state. A failed SSH call says nothing about the unit,
    # so it is retried rather than taken as the end of the run.
    while :; do
        status=0
        props="$(remote systemctl show -p ActiveState -p SubState -p Result "$unit")" || status=$?
        if [[ "$status" -eq 255 ]]; then
            echo "Could not reach staging; retrying in 30 s." >&2
            sleep 30
            continue
        elif [[ "$status" -ne 0 ]]; then
            echo "systemctl show failed on staging (exit $status)." >&2
            exit 1
        fi
        active="$(sed -n 's/^ActiveState=//p' <<<"$props")"
        sub="$(sed -n 's/^SubState=//p' <<<"$props")"
        result="$(sed -n 's/^Result=//p' <<<"$props")"
        case "$active/$sub" in
            active/exited | failed/*) break ;;
            active/* | activating/* | reloading/* | deactivating/*) sleep 30 ;;
            *)
                echo "$unit is $active/$sub: it did not run or its state is lost." >&2
                exit 1
                ;;
        esac
    done
    remote journalctl -u "$unit" --no-pager -n 15 -o cat
    if [[ "$active" != active || "$result" != success ]]; then
        echo "Transcription failed ($active/$sub, result $result). See the journal above." >&2
        exit 1
    fi
    remote "systemctl stop $unit" >/dev/null
    "{{just_executable()}}" -f "{{justfile()}}" staging-manage apply_django_chat_speakers "$1"
