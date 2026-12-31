# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Build & Test Commands

```bash
# Run all tests
uv run pytest tests/ -v

# Run a single test file
uv run pytest tests/test_cat.py -v

# Run a single test by name
uv run pytest tests/test_cat.py -k "test_name" -v

# Lint
uv run ruff check gdoc/ tests/

# CI stub gate (ensure no stub exit codes remain)
bash scripts/check-no-stubs.sh

# Install in dev mode
uv sync --extra dev
```

## Architecture

**gdoc** is a token-efficient CLI for AI agents to interact with Google Docs, Sheets and Drive. It uses Drive v3 (file ops, export, comments), Docs v1 (text replacement), Sheets v4 (spreadsheet reads and writes), and OAuth2 for auth. All three APIs must be enabled in the OAuth client's Cloud project.

### Layered Design

1. **CLI layer** (`gdoc/cli.py`): Argument parsing, subcommand dispatch, exception handling. Uses a custom `GdocArgumentParser` that exits with code 3 (not argparse's default 2). All subcommand handlers (`cmd_cat`, `cmd_edit`, etc.) live here. Imports of auth/API modules are **lazy** (inside functions) so `gdoc --help` works without Google libraries installed.

2. **API layer** (`gdoc/api/`): Thin wrappers around Google APIs. Each module translates `HttpError` into `GdocError`/`AuthError` at the API boundary — the CLI layer does not catch `HttpError`. Service objects are `lru_cache`d per account: keyed by `account_cache_key()` (resolved account + token-file identity), so a long-lived multi-account process never serves one account another account's service, and a token re-auth/removal or default-account change is picked up on the next call. The active account is a `ContextVar`; long-lived servers scope it per call with `account_context()`.
   - `api/drive.py` — Drive v3: export, list, search, file info, update content, create, copy, share
   - `api/docs.py` — Docs v1: `replace_all_text` (for the `edit` command); developer-preview requests (`insert_comment`, `get_document_threads`, `decide_suggestion`) keep all preview JSON shapes behind this boundary
   - `api/comments.py` — Drive v3 comments: list (paginated), create comment, create reply
   - `api/sheets.py` — Sheets v4: spreadsheet metadata, value reads and writes
   - `api/errors.py` — `raise_if_service_disabled()`, called first in every 403 handler: Google reports an API not enabled in the Cloud project as 403 (`SERVICE_DISABLED`), and this names the API and its enable link instead of "Permission denied"

3. **Awareness system** (`gdoc/state.py` + `gdoc/notify.py`): Tracks per-document state in `~/.config/gdoc/state/{doc_id}.json`. Before most commands, `pre_flight()` detects changes (edits, new comments, resolved/reopened) since last interaction and prints a banner to stderr. Doc edits are detected by the Docs `revisionId` saved per account in `last_revision_ids`; a handler that writes to a Doc must record the new one (`_record_acknowledged_write`/`_record_revision` when Google acknowledges it, else `command_revision=_revision_after_write(...)`), or the next command reports gdoc's own write as an outside edit. The `write` command uses version tracking to prevent conflicts (blocks unless `--force`).

4. **Formatting** (`gdoc/format.py`): Three output modes — `terse` (default), `verbose` (`--verbose`), `json` (`--json`). These flags are mutually exclusive. Errors always go to stderr as `ERR: <message>`, even in `--json` mode.

5. **Annotation engine** (`gdoc/annotate.py`): Powers `cat --comments`. Produces line-numbered content with inline comment annotations, matching anchor text to source lines.

### Exit Codes

- **0**: Success
- **1**: API/unexpected error
- **2**: Auth error (`AuthError`)
- **3**: Usage/validation error (bad args, no match, missing baseline)

### Error Handling Pattern

`GdocError` carries an `exit_code` field (default 1). `AuthError` is a subclass with exit_code=2. The `main()` function catches both and prints `ERR: <message>` to stderr. Validation errors in handlers raise `GdocError(msg, exit_code=3)`.

### Key Conventions

- Doc arguments accept both full Google URLs and bare document IDs — `_resolve_doc_id()` handles extraction
- `--quiet` skips pre-flight checks (no API calls for change detection)
- `--force` on `write` bypasses conflict detection
- All state files live under `~/.config/gdoc/` (token, credentials, per-doc state)
- Tests mock Google API calls at the `gdoc.api` layer using `pytest-mock`
