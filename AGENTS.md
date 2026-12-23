# Repository Guidelines

## Project Context

This repository is the self-hosted Django Chat site based on Django, Wagtail,
and django-cast (tracked from django-cast's `develop` branch via
`[tool.uv.sources]` in `pyproject.toml`; `uv.lock` pins the commit). When updating
django-cast or Wagtail, check the release notes for `update_index`: a deploy does
not run it (`docs/deployment.md`, "Search Index"). Current
status, staging URLs and open work: `README.md` and
`docs/implementation-status.md`.

The planning source of truth is:

- `2026-04-18_django-chat_research.md`

`../python-podcast` is a read-only structural reference for project shape,
local commands, and deployment ergonomics. Do not modify it. Do not copy
Python Podcast-specific branding, content, routes, legal pages, social links,
comments, account flows, Fediverse proxy routes, API endpoints, secrets, or
deployment configuration unless a Django Chat-specific requirement says to do
so.

## Layout

- `config/` - Django project; settings in `config/settings/` (`local` is the
  `manage.py` default, `test` for pytest, `production` for deployments). Local
  and test settings use SQLite.
- `django_chat/` - apps `core`, `imports`, `show_notes`, `sponsor`; tests live
  in each app's `tests/` package.
- `docs/` - Markdown docs rendered with Zensical (`zensical.toml`).
- `frontend/sandbox/` - frontend design sandbox; CSS conventions are in
  `docs/css-architecture.md`.

## Commands And Tooling

Python is pinned to 3.15.3 (`.python-version`, `requires-python >=3.15.2,<3.16`);
see `docs/local-development.md` for installing it with uv.

- `just --list` - discover recipes.
- `just install` - `uv sync`.
- `just manage ...` - Django management commands (`uv run python manage.py`).
- `just test` - pytest (`config.settings.test`). Browser tests are opt-in:
  `just test-browser` (sets `DJANGO_CHAT_BROWSER_TESTS=1`; needs
  `uv run playwright install chromium` once).
- `just lint` / `just format` / `just format-check` - Ruff (line length 100).
- `just typecheck` - `ty check config django_chat manage.py`.
- `just check` - lint, format check, typecheck, tests.
- `just docs` / `just docs-build` / `just docs-check` - serve, build, and run
  the CI docs gate for the Zensical site.
- Hooks: this repo uses `prek` (`prek.toml`); run `uv run prek run --all-files`.
  Do not add a second hook runner without a clear reason.
- `just dev` runs the server against the staging S3/CloudFront media backend
  (needs `sops`, `yq` and the ops-control staging secret);
  `just runserver-local-media` uses local media.

If a command needed for a slice does not exist yet, add it as part of that
slice rather than inventing an unrelated workflow.

CI (`.github/workflows/ci.yml`) is manual-only (`workflow_dispatch`); it runs
the `just check` steps, the Chromium browser suite, `scripts/check_docs.py`,
migrate checks on PostgreSQL and SQLite (plus `makemigrations --check`), and a
`pip-audit` of the lock.

## Deployment

Staging deploys through the private ops-control repository (pyinfra); this
repo has no deploy code of its own. `just deploy-staging` runs
`just deploy-one django-chat staging` in ops-control (checkout next to this one
or `OPS_CONTROL_DIR`; this checkout must be named `django-chat`). Production is
not set up. Recipes `staging-manage`, `staging-import-episodes` and
`staging-transcribe` act on the live staging host over SSH; see
`docs/new-episode.md`, `docs/deployment.md` and `docs/operations-boundary.md`.

## Quality Gates

Before considering implementation work complete, run the relevant quality
gates:

- `just check`
- `uv run prek run --all-files`
- `just docs-check` when docs change, `just test-browser` when UI/JS changes
- any narrower checks documented for the current slice

Do not claim work is ready to commit until tests are green and the configured
hooks pass. If a quality gate cannot be run, state the exact command, why it
could not be run, and what was verified instead in the handoff notes or final
response.

## Documentation And Changelog

Implementation and review work is not complete until documentation matches the
change when behavior, workflow, deployment, or user-facing usage changes.

Before committing or handing off work:

- Check whether README, `docs/` (setup, operations, implementation status), or
  the planning document need updates.
- Record notable changes in `CHANGELOG.md` under `## Unreleased`.

## Git And Commits

- Use trunk-based development in the three pool: keep `main` as the integration
  branch, keep temporary branches short-lived, and move completed work back to
  `main` before pushing or handing it off.
- Do not run `git commit`, `git push`, or destructive git commands unless the
  user explicitly asks for them.
- Before committing, ensure tests and configured hooks pass, docs are current,
  and `git status --short` contains only intended changes.
- Keep commits scoped to one logical change.
- Do not refer to yourself or to Anthropic in commit messages.
- Do not add generated-by watermarks or emoji signatures to commit messages.

## Secrets And Access

Never commit real secrets or environment-specific credentials, including:

- S3 credentials or bucket secrets
- database passwords
- Django secret keys
- Sentry DSNs
- Mailgun keys
- admin passwords
- SOPS keys or decrypted secret files

Deployment secrets and private operations repositories must stay outside this
shareable app repo unless the PRD is explicitly revised. The staging secret
lives encrypted in ops-control (`secrets/staging/django-chat.yml`).
