"""Pre-flight change detection and notification banners."""

import sys
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone

from gdoc.util import DOC_MIME

# The document the running command targets, for recording a failure.
target_doc: ContextVar[str] = ContextVar("gdoc_target_doc", default="")


@dataclass
class ChangeInfo:
    """Result of a pre-flight check."""
    is_first_interaction: bool = False
    doc_title: str = ""
    doc_owner: str = ""
    doc_modified: str = ""
    open_comment_count: int = 0
    resolved_comment_count: int = 0

    # Change detection results
    # The Docs revision moved, and not through gdoc.
    doc_edited: bool = False
    # Comment activity outside gdoc could account for that move by itself.
    comments_moved_revision: bool = False
    # Only Drive's version moved, with no revision to compare. It also counts
    # changes that aren't edits, and gdoc's own writes minutes late.
    may_have_changed: bool = False
    editor: str = ""
    old_version: int | None = None
    new_version: int | None = None

    new_comments: list[dict] = field(default_factory=list)
    new_replies: list[dict] = field(default_factory=list)
    newly_resolved: list[dict] = field(default_factory=list)
    newly_reopened: list[dict] = field(default_factory=list)

    # Pre-flight metadata for state update
    current_version: int | None = None
    preflight_timestamp: str = ""
    all_comment_ids: list[str] = field(default_factory=list)
    all_resolved_ids: list[str] = field(default_factory=list)

    # Docs revision now, and the entry saved for this account at pre-flight
    current_revision_id: str = ""
    saved_revision: dict | None = None

    # File mimeType from the pre-flight files.get (spreadsheet detection)
    mime_type: str = ""

    @property
    def has_changes(self) -> bool:
        """True if any changes were detected."""
        return (self.doc_edited or self.may_have_changed or
                bool(self.new_comments) or
                bool(self.new_replies) or bool(self.newly_resolved) or
                bool(self.newly_reopened))

    # Conflict detection: carried from state for has_conflict
    last_read_version: int | None = None

    @property
    def has_conflict(self) -> bool:
        """True if doc was edited since last read (Decision #7).

        Compares current_version against last_read_version, NOT last_version.
        If last_read_version is None (no prior read), treat as conflict.
        """
        if self.current_version is None:
            return False
        if self.last_read_version is None:
            return True  # No prior read = conflict
        return self.current_version != self.last_read_version


def _is_after(timestamp: str, reference: str) -> bool:
    """True when both ISO timestamps are readable and the first is later."""
    try:
        return (datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                > datetime.fromisoformat(reference.replace("Z", "+00:00")))
    except (AttributeError, TypeError, ValueError):
        return False


def _current_revision(doc_id: str, mime_type: str) -> str:
    """The Docs revision, or "" for other files and when it can't be read."""
    if mime_type != DOC_MIME:
        return ""
    from gdoc.api.docs import get_revision_id

    try:
        return get_revision_id(doc_id)
    except Exception:  # noqa: BLE001 — a disabled API or a timeout alike
        # Only the notice needs it, so the command goes on with Drive's
        # version instead.
        return ""


def _detect_doc_change(info: ChangeInfo, state, modified_time: str,
                       editor_name: str) -> None:
    """Fill in whether the file changed outside gdoc since the last command."""
    revision, saved = info.current_revision_id, info.saved_revision
    if revision and saved and saved["id"]:
        info.doc_edited = revision != saved["id"]
    elif revision and (
        # Another account's revision, or one gdoc couldn't learn: neither can
        # be compared, so start over from this one.
        state.last_revisions
        # State from a gdoc without last_revisions, unchanged since a read.
        or revision in state.read_revision_ids.values()
        or revision in state.limited_read_revision_ids.values()
    ):
        pass
    elif None not in (info.current_version, state.last_version):
        info.may_have_changed = info.current_version != state.last_version
        info.old_version = state.last_version
        info.new_version = info.current_version
    # Drive can learn of an edit minutes late, but then dates it to when it was
    # made. Until it shows a change newer than the last command, its last
    # editor is from before (often gdoc's own account).
    if _is_after(modified_time, state.last_seen):
        info.editor = editor_name


def pre_flight(doc_id: str, quiet: bool = False) -> ChangeInfo | None:
    """Run the pre-flight check for a document.

    Returns ChangeInfo with detected changes, or None if --quiet.
    Prints the notification banner to stderr.
    """
    target_doc.set(doc_id)
    if quiet:
        return None

    from gdoc.state import load_state, revision_account
    from gdoc.api.drive import get_file_version
    from gdoc.api.comments import list_comments

    state = load_state(doc_id)

    # Capture pre-request timestamp for last_comment_check advancement (Decision #12)
    preflight_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    # Carry last_read_version from state for conflict detection (Decision #7)
    last_read_version = state.last_read_version if state else None

    # Pre-flight API call #1: file version
    version_data = get_file_version(doc_id)
    current_version = version_data.get("version")
    modified_time = version_data.get("modifiedTime", "")
    last_modifier = version_data.get("lastModifyingUser", {})
    editor_name = (last_modifier.get("displayName") or
                   last_modifier.get("emailAddress", ""))

    # Pre-flight API call #2: comments
    start_time = state.last_comment_check if state else ""
    saved_revision = (
        state.last_revisions.get(revision_account()) if state else None
    )
    # Comment changes since the saved revision was current can explain a move
    # from it, even when a later command (another account's) showed them.
    revision_time = saved_revision["at"] if saved_revision else start_time
    # Read before the comments, so that a comment made between the two is
    # listed now rather than missing from the explanation of a move.
    mime_type = version_data.get("mimeType", "")
    current_revision_id = _current_revision(doc_id, mime_type)
    listed = list_comments(
        doc_id, start_modified_time=min(start_time, revision_time),
        include_deleted=True,
    )
    comments = [c for c in listed if not c.get("deleted")]

    info = ChangeInfo(
        current_version=current_version,
        preflight_timestamp=preflight_ts,
        last_read_version=last_read_version,
        mime_type=mime_type,
        current_revision_id=current_revision_id,
        saved_revision=saved_revision,
    )

    if state is None:
        # First interaction — build first-interaction banner
        info.is_first_interaction = True
        info.doc_modified = modified_time

        # Need file metadata for title/owner
        from gdoc.api.drive import get_file_info
        metadata = get_file_info(doc_id)
        info.doc_title = metadata.get("name", "")
        owners = metadata.get("owners", [])
        owner = owners[0] if owners else {}
        info.doc_owner = owner.get("emailAddress") or owner.get("displayName", "")

        # Count comments
        open_count = sum(1 for c in comments if not c.get("resolved", False))
        resolved_count = sum(1 for c in comments if c.get("resolved", False))
        info.open_comment_count = open_count
        info.resolved_comment_count = resolved_count

        # Initialize comment ID sets
        info.all_comment_ids = [c["id"] for c in comments if "id" in c]
        info.all_resolved_ids = [c["id"] for c in comments if c.get("resolved", False)]

    else:
        # Subsequent interaction — detect changes

        _detect_doc_change(info, state, modified_time, editor_name)

        # Comment change detection
        known_ids = set(state.known_comment_ids)
        known_resolved = set(state.known_resolved_ids)

        for c in comments:
            cid = c.get("id", "")
            resolved = c.get("resolved", False)

            if cid not in known_ids:
                # New comment
                info.new_comments.append(c)
            else:
                # Existing comment — check for new replies and resolve/reopen
                replies = c.get("replies", [])
                new_replies = [
                    r for r in replies
                    if not r.get("action") and r.get("createdTime", "") > start_time
                    and r.get("id") not in state.own_reply_ids
                ]
                if new_replies:
                    info.new_replies.append({**c, "replies": new_replies})

                if resolved and cid not in known_resolved:
                    info.newly_resolved.append(c)
                elif not resolved and cid in known_resolved:
                    info.newly_reopened.append(c)

        # Comments move the Docs revision as text does. Editing or deleting
        # one prints no line of its own.
        info.comments_moved_revision = bool(
            info.new_comments or info.new_replies
            or info.newly_resolved or info.newly_reopened
        ) or any(
            _is_after(c.get("modifiedTime", ""), revision_time) for c in listed
        )

        # Build full comment ID sets for state update
        all_ids = set(state.known_comment_ids)
        all_resolved = set(state.known_resolved_ids)
        for c in comments:
            cid = c.get("id", "")
            if cid:
                all_ids.add(cid)
                if c.get("resolved", False):
                    all_resolved.add(cid)
                elif cid in all_resolved:
                    all_resolved.discard(cid)
        info.all_comment_ids = sorted(all_ids)
        info.all_resolved_ids = sorted(all_resolved)

    # Print the banner to stderr
    _print_banner(info, state)

    return info


def _format_time_ago(last_seen: str) -> str:
    """Format a human-readable 'time ago' string from an ISO timestamp."""
    if not last_seen:
        return ""
    try:
        then = datetime.fromisoformat(last_seen.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        delta = now - then
        seconds = int(delta.total_seconds())
        if seconds < 60:
            return f"{seconds} sec ago"
        minutes = seconds // 60
        if minutes < 60:
            return f"{minutes} min ago"
        hours = minutes // 60
        if hours < 24:
            return f"{hours} hr ago"
        days = hours // 24
        return f"{days} day ago" if days == 1 else f"{days} days ago"
    except (ValueError, TypeError):
        return ""


def _print_banner(info: ChangeInfo, state) -> None:
    """Print the notification banner to stderr (Decision #4)."""
    if info.is_first_interaction:
        _print_first_interaction_banner(info)
        return

    if not info.has_changes:
        return

    # Build change lines
    time_ago = _format_time_ago(state.last_seen if state else "")
    header = f"--- since last interaction ({time_ago}) ---" if time_ago else "--- since last interaction ---"
    print(header, file=sys.stderr)

    by = f" by {info.editor}" if info.editor else ""
    if info.doc_edited and (info.saved_revision or {}).get("unsure"):
        print(
            " \u270e may have been edited outside gdoc, or by a gdoc command "
            "that failed partway",
            file=sys.stderr,
        )
    elif info.doc_edited and info.comments_moved_revision:
        print(
            " \u270e text may have been edited outside gdoc too (not your own "
            "write); comment activity hides whether it was",
            file=sys.stderr,
        )
    elif info.doc_edited:
        print(f" \u270e edited outside gdoc{by} (not your own write)",
              file=sys.stderr)
    elif info.may_have_changed:
        print(
            f" \u270e may have been changed outside gdoc{by} "
            f"(v{info.old_version} \u2192 v{info.new_version})",
            file=sys.stderr,
        )

    for c in info.new_comments[:3]:
        author = c.get("author", {})
        name = author.get("emailAddress") or author.get("displayName", "")
        content = c.get("content", "")
        cid = c.get("id", "")
        if len(content) > 60:
            content = content[:57] + "..."
        print(f' \U0001f4ac new comment #{cid} by {name}: "{content}"', file=sys.stderr)

    for c in info.new_replies[:3]:
        cid = c.get("id", "")
        replies = c.get("replies", [])
        if replies:
            last_reply = replies[-1]
            author = last_reply.get("author", {})
            name = author.get("emailAddress") or author.get("displayName", "")
            content = last_reply.get("content", "")
            if len(content) > 60:
                content = content[:57] + "..."
            print(f' \u21a9 new reply on #{cid} by {name}: "{content}"', file=sys.stderr)

    for c in info.newly_resolved[:3]:
        cid = c.get("id", "")
        replies = c.get("replies", [])
        resolver = ""
        for r in reversed(replies):
            if r.get("action") == "resolve":
                author = r.get("author", {})
                resolver = author.get("emailAddress") or author.get("displayName", "")
                break
        if not resolver:
            resolver = "unknown"
        print(f" \u2713 comment #{cid} resolved by {resolver}", file=sys.stderr)

    for c in info.newly_reopened[:3]:
        cid = c.get("id", "")
        replies = c.get("replies", [])
        reopener = ""
        for r in reversed(replies):
            if r.get("action") == "reopen":
                author = r.get("author", {})
                reopener = author.get("emailAddress") or author.get("displayName", "")
                break
        if not reopener:
            reopener = "unknown"
        print(f" \u21ba comment #{cid} reopened by {reopener}", file=sys.stderr)

    omitted = sum(max(0, len(items) - 3) for items in (
        info.new_comments, info.new_replies, info.newly_resolved, info.newly_reopened,
    ))
    if omitted:
        print(
            f" {omitted} more comment updates; use `gdoc comments` for details",
            file=sys.stderr,
        )
    print("---", file=sys.stderr)


def _print_first_interaction_banner(info: ChangeInfo) -> None:
    """Print the first-interaction banner (Decision #8)."""
    print("--- first interaction with this doc ---", file=sys.stderr)

    modified_date = info.doc_modified[:10] if info.doc_modified else ""
    print(
        f' \U0001f4c4 "{info.doc_title}" by {info.doc_owner}, last edited {modified_date}',
        file=sys.stderr,
    )

    parts = []
    if info.open_comment_count > 0:
        parts.append(f"{info.open_comment_count} open comment{'s' if info.open_comment_count != 1 else ''}")
    if info.resolved_comment_count > 0:
        parts.append(f"{info.resolved_comment_count} resolved")
    if parts:
        print(f" \U0001f4ac {', '.join(parts)}", file=sys.stderr)

    print("---", file=sys.stderr)
