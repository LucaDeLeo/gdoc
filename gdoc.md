# gdoc — CLI for Google Docs & Drive

A token-efficient CLI designed for AI agents to interact with Google Docs and Google Drive via bash.

## Design Principles

1. **Token-efficient output** — terse by default, `--json` for machine parsing, `--verbose` for humans
2. **Intuitive verbs** — `ls`, `cat`, `edit`, `write`, `comment` feel like unix commands
3. **Minimal round-trips** — compound operations in single commands where possible
4. **Pipe-friendly** — reads stdin, writes stdout, exits with proper codes

## Command Reference

```
gdoc auth                                    # OAuth2 flow, stores creds in ~/.config/gdoc/
gdoc ls [FOLDER_ID] [--type docs|sheets|all] # List files (default: root)
gdoc find "query"                            # Search by name/content
gdoc cat DOC_ID                              # Export doc as markdown to stdout
gdoc cat DOC_ID --comments                   # Line-numbered with comment annotations
gdoc cat DOC_ID --plain                      # Export as plain text
gdoc cat DOC_ID --footnotes                  # Also show footnotes ([^n]; with --tab/--all-tabs too)
gdoc cat DOC_ID > local.md                   # Save locally

gdoc edit DOC_ID "old text" "new text"       # Find unique match & replace (works inside tables)
gdoc edit DOC_ID "old text" "new text" --all # Replace all occurrences
gdoc edit DOC_ID "old" "new" --normalize     # Match through smart quotes/dashes (’ matches ')
gdoc edit DOC_ID --cell "Label" "new value"  # Replace the table cell right of a label
gdoc edit DOC_ID --cell 7,1 "new value"      # Replace cell by ROW,COL (--table N, default 0)
printf 'multi\nline' | gdoc edit DOC_ID --cell "Notes" -  # '-' reads an arg from stdin
gdoc suggest DOC_ID "old text" "new text"    # Same as edit, but as a suggested edit to review
gdoc nest DOC_ID "item text"                 # Nest a list item (and sub-items) one level
gdoc unnest DOC_ID "item text" --levels 2    # Unnest; --to "last item" for a range
gdoc write DOC_ID FILE.md                    # Overwrite doc body from local markdown

gdoc comments DOC_ID                         # List open comments
gdoc comments DOC_ID --all                   # Include resolved
gdoc comment DOC_ID "comment text"           # Add unanchored comment
gdoc reply DOC_ID COMMENT_ID "reply text"    # Reply to a comment
gdoc comment DOC_ID "text" --quote "doc text" --assign EMAIL   # Assigned anchored comment (preview)
gdoc reply DOC_ID COMMENT_ID "text" --reassign EMAIL          # Reassign an assigned thread (preview)
gdoc reply DOC_ID suggest.xxx "text"                          # Reply on a suggestion thread (preview)
gdoc edit-comment DOC_ID THREAD_ID POST_ID "new text"         # Edit a post you wrote; THREAD_ID may be suggest.xxx (preview)
gdoc delete-comment DOC_ID COMMENT_ID --force                 # Delete a whole comment
gdoc delete-comment DOC_ID THREAD_ID POST_ID --force          # Delete one reply you wrote (preview)
gdoc resolve DOC_ID COMMENT_ID              # Resolve a comment
gdoc reopen DOC_ID COMMENT_ID               # Reopen a resolved comment

gdoc suggestions DOC_ID                      # List open suggestion threads (--all: decided too; preview)
gdoc suggestions DOC_ID suggest.xxx          # One suggestion thread in full (preview)
gdoc suggestion DOC_ID suggest.xxx --accept  # Or --reject, or --delete [--force] (preview)

gdoc info DOC_ID                             # Title, owner, last modified, word count
gdoc share DOC_ID EMAIL [--role reader|writer|commenter] [--no-notify]  # --no-notify skips Google's email
gdoc new "Document Title" [--folder FOLDER_ID]  # Create blank doc
gdoc cp DOC_ID "Copy Title"                  # Duplicate a doc

gdoc revisions DOC_ID                        # List retained revisions (alias: history)
gdoc cat DOC_ID --revision REV               # Export a past revision
gdoc pull DOC_ID FILE --revision REV         # Download a past revision (not pushable)
gdoc diff DOC_ID --rev prev                  # Word-diff the most recent edit
gdoc diff DOC_ID --rev 69..190               # Word-diff two revisions
gdoc diff DOC_ID --since 2026-06-10T19:00Z   # What changed since a timestamp
gdoc diff DOC_ID --rev A..B --format html --with-comments --out review.html
# REV selectors: id | latest | head | prev | head~N | @ISO
```

### `cat --comments` (Annotated View)

This is the "full picture" mode — what a human sees when they look at the doc.
Output uses line-numbered format (like Claude Code's Read tool) with comment
annotations on un-numbered lines. Numbered lines = content, un-numbered = metadata.

```bash
$ gdoc cat 1aBcDeFg --comments
--- no changes ---
     1	# Q3 Planning Doc
     2
     3	We need to ship the roadmap by end of month.
      	  [#1 open] alice@co.com on "ship the roadmap":
      	    "This paragraph needs a citation"
      	    > bob@co.com: "Added, see line 42"
     4
     5	The budget is $2M for infrastructure.
      	  [#3 open] carol@co.com on "budget is $2M":
      	    "Can we add metrics here?"
```

The agent sees exactly what it can `edit` (numbered lines) and what's discussion
context (un-numbered lines). This matches the Read/Edit pattern from Claude Code —
line numbers are a display prefix, not part of the content.

Placement uses each comment's live anchor from the Docs API Developer Preview
(`documents.get` with `commentsViewMode`): the text the comment covers now. The
CLI finds that text in the markdown and places the annotation after the line
where the anchor ends. Drive's `quotedFileContent` can't show whether a comment
is still attached, because Drive never updates it after an edit. It is used
only for comments with no live anchor, such as ones created through the Drive
API (including gdoc's own `comment --quote` fallback).

Comments not placed inline go at the bottom, with a note when there is one:

```
      	[UNANCHORED]
      	  [#5 open] dave@co.com: "General feedback: great doc"
      	  [#6 open] [detached] erin@co.com: "Cite this?"
      	  [#7 open] [attached, location not found] frank@co.com: "Crop this image"
```

`[detached]` means the anchored text is all gone (Docs shows "Original content
deleted"). `[attached, location not found]` means the comment is attached but
its text can't be pinned to one line: it is on an image, on footnote text, or on
heading text that a table of contents may repeat, or the document or its
comments changed while it was being read. `--json` reports the
source as `"anchors"`: `live`, `live_no_locations` (lines dropped; status from
a read just before the text shown), `quoted_text`, or `none` (no
comments). When live anchors can't be read (no preview access, no comment
access, or the request fails), the CLI warns and places every comment by its
quoted text instead; if the comments also keep changing during the read, the
warning says so and no comment is placed. The labels say what was matched,
not whether the comment is attached: `[quoted text found]`, `[quoted text not found (edited or
detached)]`, `[quoted text ambiguous]` or `[quoted text too short]`.

## Awareness System — "What Changed?"

The core insight: every time the CLI runs a command against a doc, it first checks
what changed since the last interaction. This gives the agent the same situational
awareness as a human staring at the Google Docs tab.

### State Tracking

```
~/.config/gdoc/state/{DOC_ID}.json
{
  "last_seen": "2025-01-20T14:30:00Z",     // last time we interacted
  "last_version": 847,                       // doc version number
  "last_comment_check": "2025-01-20T14:30:00Z",
  "known_comment_ids": ["AAA", "BBB"],       // to detect new vs updated
  "last_revisions": {                        // Docs revision each account last knew
    "work": {"id": "ALm37B…", "at": "2025-01-20T14:30:00Z"}
  }
}
```

### On Every Command (pre-flight check)

Before executing any command targeting a DOC_ID, the CLI does:

1. `files.get(fileId, fields="modifiedTime,version,lastModifyingUser")` — 1 API call
2. `comments.list(fileId, startModifiedTime=last_comment_check, fields="...")` — 1 API call
3. For a Google Doc, `documents.get(fields="revisionId")` — 1 API call
4. Compare against stored state → build notification list
5. Print notifications → execute actual command → update stored state

This adds ~500ms overhead (3 lightweight API calls) but gives the agent full awareness.

Edits to a Doc are detected by its revision, because Drive's `version` can trail
the content by minutes and also moves when nobody edited. gdoc's own
writes move the stored revision to the one Google acknowledged, but only when
they started from a revision the caller knew, so the next command still reports
an edit that slipped in before a text write. Comments, `add-tab` and
`rename-tab` can miss one made in the fraction of a second around them. Revision IDs can't be compared
across users, so each account keeps its own.

### Notification Banner

```bash
$ gdoc edit 1aBcDeFg "old text" "new text"
--- since last interaction (3 min ago) ---
 ✎ text may have been edited outside gdoc too (not your own write); comment activity hides whether it was
 💬 new comment #3 by carol@co.com: "Can we add metrics here?"
 ↩ new reply on #1 by bob@co.com: "Done, added the citation"
 ✓ comment #2 resolved by alice@co.com
---
OK replaced 1 occurrence
```

```bash
$ gdoc cat 1aBcDeFg
--- since last interaction (10 min ago) ---
 ✎ edited outside gdoc by Alice Wu (not your own write)
---
# Q3 Planning Doc

We need to ship the roadmap by...
```

```bash
$ gdoc cat 1aBcDeFg
--- no changes ---
# Q3 Planning Doc
...
```

When there are no changes, the banner is a single line so it's cheap on tokens.
When there ARE changes, the agent sees them before its own command output.

### Notification Types

| Symbol | Meaning | Detection Method |
|--------|---------|-----------------|
| `✎` edited outside gdoc | Doc edited, and not by gdoc | `revisionId` moved past the stored one |
| `✎` text may have been edited outside gdoc too | Comments changed, and perhaps the text | `revisionId` moved, with comment activity since the last command |
| `✎` may have been edited outside gdoc, or by a gdoc command that failed partway | Edited, perhaps by a write that reported an error | `revisionId` moved since a failed write |
| `✎` may have been changed outside gdoc | A file with no Docs revision may have changed | `version` field changed |
| `💬` | New comment | comment ID not in `known_comment_ids` |
| `↩` | New reply on existing comment | comment's `modifiedTime` changed, check replies |
| `✓` | Comment resolved | `resolved: true` on previously open comment |
| `↺` | Comment reopened | `resolved: false` on previously resolved comment |

### Conflict Awareness

If the agent is about to `edit` or `write`, but the doc was edited since last `cat`:

```bash
$ gdoc edit 1aBcDeFg "old text" "new text"
--- since last interaction (5 min ago) ---
 ✎ edited outside gdoc by Alice Wu (not your own write)
 ⚠ WARNING: doc changed since your last read. Run `gdoc cat` to refresh.
---
OK replaced 1 occurrence
```

The warning is informational (doesn't block) because `replaceAllText` is safe — it
matches current text. But `write` (full overwrite) WILL block:

```bash
$ gdoc write 1aBcDeFg local.md
--- since last interaction (5 min ago) ---
 ✎ edited outside gdoc by Alice Wu (not your own write)
---
ERR: doc modified since last read. Use --force to overwrite, or `gdoc cat` first.
```

Writes check a baseline per tab: a complete Markdown read of tab X (`gdoc cat
DOC --tab X`, a `?tab=` URL, or `cat --all-tabs`) at the document's current
revision. A default `cat` reads the first tab, and a read of another tab doesn't
count. Without one they refuse with `no complete read baseline for the selected
tab`. The revision is per document, so an edit in any tab still trips the check.
`write` of a pulled file checks the file's own `gdoc-revision` instead.

### `--quiet` Flag

For batch operations or when the agent doesn't need awareness:

```bash
$ gdoc edit 1aBcDeFg "old" "new" --quiet
OK replaced 1 occurrence
```

Skips the pre-flight check entirely — saves up to 3 API calls.

### First Interaction (no stored state)

```bash
$ gdoc cat 1aBcDeFg
--- first interaction with this doc ---
 📄 "Q3 Planning Doc" by alice@co.com, last edited 2025-01-20
 💬 3 open comments, 1 resolved
---
# Q3 Planning Doc
...
```

## Output Design (token-efficient by default)

```bash
$ gdoc ls
ID                             TITLE                    MODIFIED
1aBcDeFgHiJkLmNoPqRsTuVwXyZ   Q3 Planning Doc          2025-01-15
2xYzAbCdEfGhIjKlMnOpQrStUv   Meeting Notes 2025-01    2025-01-20

$ gdoc comments 1aBcDeFg
#1 [open] alice@co.com 2025-01-15
  "This paragraph needs a citation"
  → bob@co.com: "Added, see line 42"
#2 [open] carol@co.com 2025-01-18
  "Should we include the Q2 comparison?"

$ gdoc cat 1aBcDeFg
# Q3 Planning Doc

We need to finalize the roadmap by...

$ gdoc edit 1aBcDeFg "finalize the roadmap" "ship the roadmap"
OK replaced 1 occurrence

$ gdoc resolve 1aBcDeFg 1
OK resolved comment #1

$ gdoc info 1aBcDeFg --json
{"id":"1aBcDeFg","title":"Q3 Planning Doc","owner":"alice@co.com","modified":"2025-01-15T10:30:00Z"}
```

## Architecture

```
gdoc/
├── __init__.py
├── __main__.py          # entry: `python -m gdoc` or `gdoc` via pip
├── cli.py               # argparse command routing
├── auth.py              # OAuth2 flow + credential storage
├── api/
│   ├── __init__.py
│   ├── drive.py         # Drive API v3: list, search, share, export, upload
│   ├── docs.py          # Docs API v1: batchUpdate (replaceAllText)
│   └── comments.py      # Drive API v3: comments + replies CRUD
├── state.py             # Per-doc state tracking (~/.config/gdoc/state/)
├── notify.py            # Pre-flight change detection + banner formatting
├── annotate.py          # Line-numbered comment annotation for `cat --comments`
├── format.py            # Output formatters (table, json, plain)
└── util.py              # ID extraction from URLs, error handling
```

## API Mapping

### Read Operations (Drive API v3)

| Command | API Call | Notes |
|---------|----------|-------|
| `ls` | `files.list(q="...", fields="files(id,name,modifiedTime)")` | Paginates automatically |
| `find` | `files.list(q="name contains '...' or fullText contains '...'")` | Drive search syntax |
| `cat` | `files.export(fileId, mimeType='text/markdown')` | Native md export since 2024 |
| `cat --plain` | `files.export(fileId, mimeType='text/plain')` | |
| `info` | `files.get(fileId, fields="id,name,owners,modifiedTime,...")` | |

### Write Operations (Docs API v1 — batchUpdate)

| Command | Request Type | Notes |
|---------|-------------|-------|
| `edit` | `replaceAllText` | Checks uniqueness first; `--all` skips uniqueness check. Supports `--case-sensitive` |

### Write (Full Doc Replace via Drive API v3)

| Command | API Call | Notes |
|---------|----------|-------|
| `write` | `files.update` with media upload | Upload .md, set `mimeType='application/vnd.google-apps.document'` to convert |

The `write` command does a full overwrite. Strategy:
1. Read the local `.md` file
2. Upload it as media to Drive via `files.update` on the existing doc ID
3. Drive auto-converts markdown → Google Doc formatting

**Caveat**: This is a full overwrite — it replaces the entire doc body. For surgical edits, use `edit`.

**Note on `--tab` writes**: writing into a specific tab (`write --tab` / `insert --tab`) does not use Drive's importer — it hand-builds Docs API requests from a markdown *subset*: headings, bold/italic/bold-italic, strikethrough, inline code, links, nested emphasis, bullet/numbered lists (incl. nesting), blockquotes, horizontal rules, fenced code blocks, and tables (with inline formatting inside cells). Images are inserted natively and nested lists get native nesting levels. Anything else unrecognized passes through as literal text. Backslash escapes follow CommonMark (a `\` before ASCII punctuation is dropped, e.g. `\*` → `*`, `50\%` → `50%`), matching the importer.

### Comments (Drive API v3)

| Command | API Call | Notes |
|---------|----------|-------|
| `comments` | `comments.list(fileId, fields="comments(id,content,author,resolved,replies,...)")` | |
| `comment` | `comments.create(fileId, body={content: "..."})` | Unanchored comment |
| `reply` | `replies.create(fileId, commentId, body={content: "..."})` | |
| `resolve` | `replies.create(fileId, commentId, body={action: "resolve"})` | Must be a reply with `action` field |
| `reopen` | `replies.create(fileId, commentId, body={action: "reopen"})` | |

**Key insight from API research**: You can't directly set `resolved=true` on a comment. You must create a reply with `action: "resolve"`. This is how the Google Docs UI works too.

## Auth Strategy

```python
# ~/.config/gdoc/credentials.json  — OAuth2 client secrets (user provides)
# ~/.config/gdoc/token.json         — cached access/refresh token

SCOPES = [
    'https://www.googleapis.com/auth/drive',           # full drive access
    'https://www.googleapis.com/auth/documents',        # docs read/write
]
```

Flow:
1. `gdoc auth` — prompts user to place `credentials.json` in `~/.config/gdoc/`
2. Opens browser for OAuth2 consent
3. Stores refresh token in `~/.config/gdoc/token.json`
4. All subsequent commands auto-refresh silently

## URL-to-ID Resolution

Agents and users often paste full URLs. The CLI should accept both:

```bash
gdoc cat 1aBcDeFgHiJkLmNoPqRsTuVwXyZ
gdoc cat "https://docs.google.com/document/d/1aBcDeFgHiJkLmNoPqRsTuVwXyZ/edit"
```

Regex: `r'/d/([a-zA-Z0-9_-]+)'` extracts the ID from any Google Docs/Drive URL.

### Tab URLs (`?tab=`)

Google's editor adds `?tab=<id>` to the URL of an open tab. A pasted tab URL acts
like `--tab <id>` (matched by ID only) for `cat`, `pull`, Markdown `export`, file
`diff`, `edit` (incl. `--cell`), `write`, `insert`, `toc`, `structure`,
`insert-image`, `suggest`, `nest` and `unnest`:

```bash
# Same as: gdoc nest --tab t.abc123 DOC "Bravo"
gdoc nest "https://docs.google.com/document/d/DOC/edit?tab=t.abc123" "Bravo"
```

- An explicit `--tab` (or `cat --all-tabs`) beats the URL.
- `?tab=t.0` is ignored: the editor adds it for the first tab, so it isn't a
  choice. Pass `--tab t.0` to target that tab on purpose.
- A URL tab plus a whole-doc flag (`cat`/`pull --revision`,
  `write --force-collapse-tabs`) is an error, exit 3.
- Commands that can't target a tab (non-Markdown `export`, revision `diff`,
  `comments`, `comment`, `images`) ignore a URL tab and print a stderr `NOTE:`
  saying so; `push` writes its file's `tab` and notes a `?tab=` in its `gdoc` key.

### Sheets URLs (`?gid=` or `#gid=`)

`cat` reads the linked worksheet unless `--tab` or `--all-tabs` overrides
it. Without a selection it reads the first worksheet. `cells` writes or
appends to the linked worksheet for an unqualified range like `A1:B2`.
An explicit `Data!A1:B2`, worksheet name, or named range overrides the link.
Quote a worksheet name that looks like a cell reference (`"'Q4'"` in the shell).
Both commands match `gid` by ID only, including zero.
Unknown, invalid, or conflicting IDs exit 3
when the link selects the worksheet.

## Error Handling

```
$ gdoc cat nonexistent_id
ERR: file not found (404)

$ gdoc edit 1aBc "text not in doc" "new"
ERR: no match found for "text not in doc"

$ gdoc edit 1aBc "common word" "new"
ERR: multiple matches (3 found). Use --all to replace all occurrences.

$ gdoc cat SHEET_ID   # Sheets API not enabled in the OAuth client's project
ERR: Google Sheets API is disabled for this OAuth client's Cloud project. Enable it: https://console.developers.google.com/apis/api/sheets.googleapis.com/overview?project=N (if you just enabled it, wait a few minutes and retry)
```

A disabled API is a setup problem in the Cloud project of the OAuth client
gdoc is using (`GDOC_CLIENT_ID`/`GDOC_CLIENT_SECRET`, `GDOC_CLIENT_CREDENTIALS`
or `credentials.json`, whichever is active), not a sharing problem. The link
Google returns already names that project; enable the API there (README setup
step 2). `Permission denied: <id>` is reserved for other 403s.

Exit codes: 0=success, 1=API error, 2=auth error, 3=usage error
(`diff` is the exception: exit 1 means the contents differ, like `diff(1)`)

## Dependencies

```text
google-api-python-client    # Drive + Docs API
google-auth-oauthlib        # OAuth2 flow
google-auth-httplib2        # HTTP transport
requests                    # revision exportLinks downloads
```

No other dependencies. Intentionally minimal.

## Key Implementation Notes

1. **Markdown export is native** — Drive API supports `text/markdown` as an export MIME type since July 2024. No conversion library needed.

2. **Markdown import via Drive** — Upload `.md` with `mimeType='application/vnd.google-apps.document'` and Drive converts it. Alternatively, `files.copy` a markdown file with that mimeType.

3. **`edit` is the workhorse for agents** — mirrors Claude Code's Edit tool. Agents `cat` the doc, find the text to change, and `edit` it with an exact unique match. No index math needed.

4. **Ordinary comment CRUD uses the Drive API; a few operations use the Docs API preview** — Listing, creating, replying, resolving, reopening and deleting comments go through Drive v3 `comments`/`replies`. Anchored comments (`comment --quote`), assignment (`--assign`, `reply --reassign`), suggestion-thread replies, and editing or deleting a single post use the Docs API's native comment threads (`documents.batchUpdate` `insertComment` / `addCommentReply` / `updateCommentPost` / `deleteCommentReply`, Workspace Developer Preview), verified by `documents.get` with `commentsViewMode`. Drive reply IDs and native post IDs are the same values.

5. **`write` is destructive** — Full doc replacement. Blocked when doc changed since last read unless `--force` is passed. Agents should prefer `edit` for targeted edits.

## Future Extensions

- `gdoc diff DOC_ID FILE.md` — show diff between remote and local
- `gdoc pull DOC_ID FILE.md` — alias for `cat DOC_ID > FILE.md`  
- `gdoc watch DOC_ID` — poll for changes / new comments
- `gdoc export DOC_ID --format pdf|docx|html`
