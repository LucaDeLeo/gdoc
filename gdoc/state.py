"""Per-document state tracking for the awareness system."""

import json
import os
import tempfile
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path

from gdoc.util import STATE_DIR, resolve_account


@dataclass
class DocState:
    """Tracks last-known state of a document for change detection."""
    last_seen: str = ""                          # ISO timestamp
    last_version: int | None = None              # doc version number
    last_read_version: int | None = None         # version at last cat/info
    last_comment_check: str = ""                 # ISO timestamp for comments.list
    known_comment_ids: list[str] = field(default_factory=list)
    known_resolved_ids: list[str] = field(default_factory=list)
    # Only content actually exposed to the caller establishes these baselines.
    read_revision_ids: dict[str, str] = field(default_factory=dict)
    # Reads that named native content their Markdown leaves out: they pin the
    # revision for targeted edits, but a replacement also needs loss consent.
    limited_read_revision_ids: dict[str, str] = field(default_factory=dict)
    image_reference_ids: dict[str, str] = field(default_factory=dict)
    # The Docs revision each account last knew, for the "edited outside gdoc"
    # notice: {account: {"id": revision, "at": when it was current}}. Keyed by
    # account because Google doesn't let users share revision IDs. An "" id
    # means gdoc wrote the doc but couldn't learn the new revision; "unsure"
    # that a gdoc command failed since and may have written part of its change.
    last_revisions: dict[str, dict] = field(default_factory=dict)
    # Replies gdoc wrote, so the next command doesn't report them as new.
    own_reply_ids: list[str] = field(default_factory=list)


def _state_path(doc_id: str) -> Path:
    """Return the path to a document's state file."""
    return STATE_DIR / f"{doc_id}.json"


def load_state(doc_id: str) -> DocState | None:
    """Load state for a document. Returns None if no state exists (first interaction)."""
    path = _state_path(doc_id)
    if not path.exists():
        return None
    try:
        with open(path) as f:
            data = json.load(f)
        return DocState(**{k: v for k, v in data.items() if k in DocState.__dataclass_fields__})
    except (json.JSONDecodeError, TypeError, KeyError):
        return None


def save_state(doc_id: str, state: DocState) -> None:
    """Save state atomically using temp file + rename."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = _state_path(doc_id)
    fd, tmp_path = tempfile.mkstemp(dir=STATE_DIR, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(state), f)
        os.rename(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def revision_account() -> str:
    """The key of the active account in ``DocState.last_revisions``."""
    return resolve_account() or ""


def _known_revision(state: DocState, change_info) -> dict | None:
    """The revision this account has been told about, before any new write.

    That is what pre-flight saw, unless the saved entry was replaced since:
    then this command's own write, or a parallel gdoc process, recorded a
    later one.
    """
    saved = state.last_revisions.get(revision_account())
    if (change_info is not None and change_info.current_revision_id
            and saved == change_info.saved_revision):
        return {"id": change_info.current_revision_id,
                "at": change_info.preflight_timestamp}
    return saved


def _set_written_revision(state: DocState, revision_id: str) -> None:
    """Record the revision gdoc's own write produced ("" when unknown).

    Other accounts' revisions predate the write, so comparing with them would
    report it as an outside edit.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    state.last_revisions = {revision_account(): {"id": revision_id, "at": now}}


def _carry_revision(
    state: DocState, change_info, input_revision_id: str,
    acknowledged_revision_id: str, rebased: bool = False,
    document_tab_ids: list[str] | None = None,
) -> None:
    """Move the known revision past a write pinned to *input_revision_id*.

    It moves only when the write started from a revision the caller knew, or
    had read all of (*document_tab_ids* names every tab). Otherwise someone
    else edited in between, and keeping the older revision lets the next
    command say so.
    """
    known = _known_revision(state, change_info)
    known_id = known["id"] if known else ""
    seen = input_revision_id == known_id or bool(document_tab_ids) and all(
        input_revision_id in (state.read_revision_ids.get(tab_id),
                              state.limited_read_revision_ids.get(tab_id))
        for tab_id in document_tab_ids
    )
    if not acknowledged_revision_id:
        _set_written_revision(state, "")
    elif not rebased and (seen or not known_id):
        _set_written_revision(state, acknowledged_revision_id)
    elif known:
        state.last_revisions[revision_account()] = known


def record_failed_command(doc_id: str) -> None:
    """Note that a failed command may have written part of its change.

    The next revision move can then be gdoc's own, so the notice must not say
    it wasn't.
    """
    state = load_state(doc_id)
    if state is None or not state.last_revisions:
        return
    for revision in state.last_revisions.values():
        revision["unsure"] = True
    save_state(doc_id, state)


def update_state_after_command(
    doc_id: str,
    change_info,  # ChangeInfo | None (from pre_flight)
    command: str,
    quiet: bool = False,
    command_version: int | None = None,
    comment_state_patch: dict | None = None,
    full_doc_write: bool = False,
    metadata_only_write: bool = False,
    command_revision: str | None = None,
) -> None:
    """Update per-doc state after a successful command.

    Args:
        doc_id: The document ID.
        change_info: ChangeInfo from pre_flight, or None if --quiet.
        command: The command name (e.g., "cat", "info", "edit").
        quiet: Whether --quiet was passed.
        command_version: Version from command's own API response (for info command).
        comment_state_patch: Optional dict with targeted comment state mutations.
            Keys: "add_comment_id", "add_resolved_id", "remove_resolved_id",
            "remove_comment_id", "add_reply_id".
        full_doc_write: True when the command replaced the entire document
            content, so the write doubles as a read of the whole doc.
        metadata_only_write: True when the command bumped the version
            without touching content (mv/rename). If the read baseline was
            current at pre-flight, it is carried forward past our own
            version bump so the next content write doesn't see a phantom
            conflict.
        command_revision: Docs revision read just after a write that Google
            doesn't acknowledge with one (comments, a new doc); "" when that
            read failed. None for every other command, and when the write
            followed an outside edit the caller hasn't been told about.
    """
    state = load_state(doc_id) or DocState()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    state.last_seen = now

    is_read = command in ("cat", "pull", "export", "structure")

    if command_revision is not None:
        _set_written_revision(state, command_revision)
    elif known := _known_revision(state, change_info):
        state.last_revisions[revision_account()] = known

    if quiet:
        # Decision #14: --quiet state update rules
        if command == "info" and command_version is not None:
            state.last_version = command_version
    elif change_info is not None:
        # Normal (non-quiet) run: update from pre-flight data
        if change_info.current_version is not None:
            state.last_version = change_info.current_version
            if is_read:
                state.last_read_version = change_info.current_version

        # Advance last_comment_check to pre-request timestamp (Decision #12)
        if change_info.preflight_timestamp:
            state.last_comment_check = change_info.preflight_timestamp

        # Update comment ID sets
        if change_info.all_comment_ids:
            state.known_comment_ids = change_info.all_comment_ids
        if change_info.all_resolved_ids is not None:
            state.known_resolved_ids = change_info.all_resolved_ids

    # Override last_version with post-mutation version for edit/write
    # (the pre-flight version is from BEFORE the mutation; this is from AFTER)
    if command_version is not None and command not in ("cat", "info"):
        state.last_version = command_version
        # A successful full-content write doubles as a read: the doc now
        # contains exactly what we sent, so advance the conflict baseline.
        # Without this, a later push false-conflicts against our own write.
        # Partial writes (tab-scoped, find/replace) must NOT advance it —
        # the rest of the doc may hold changes the writer never saw.
        if full_doc_write:
            state.last_read_version = command_version
        elif (
            metadata_only_write
            and change_info is not None
            and change_info.current_version is not None
            and not change_info.has_conflict
            and command_version == change_info.current_version + 1
        ):
            # Content is untouched, the baseline was current going in,
            # and the post-op version is exactly one past the pre-flight
            # read — the bump is attributable solely to our own metadata
            # change. A bigger jump means a concurrent edit slipped in
            # between pre-flight and the mutation; with --quiet
            # (change_info None) or a stale baseline there's no proof
            # either. In all those cases leave the baseline alone — a
            # spurious conflict later is recoverable, marking unseen
            # content as read is not.
            state.last_read_version = command_version

    # Apply comment mutation patch (both quiet and non-quiet)
    # Per CONTEXT.md Decision #10
    if comment_state_patch:
        if "add_comment_id" in comment_state_patch:
            cid = comment_state_patch["add_comment_id"]
            if cid not in state.known_comment_ids:
                state.known_comment_ids.append(cid)
        if "add_reply_id" in comment_state_patch:
            state.own_reply_ids.append(comment_state_patch["add_reply_id"])
        if "add_resolved_id" in comment_state_patch:
            rid = comment_state_patch["add_resolved_id"]
            if rid not in state.known_resolved_ids:
                state.known_resolved_ids.append(rid)
        if "remove_resolved_id" in comment_state_patch:
            rid = comment_state_patch["remove_resolved_id"]
            state.known_resolved_ids = [x for x in state.known_resolved_ids if x != rid]
        if "remove_comment_id" in comment_state_patch:
            cid = comment_state_patch["remove_comment_id"]
            state.known_comment_ids = [x for x in state.known_comment_ids if x != cid]
            state.known_resolved_ids = [x for x in state.known_resolved_ids if x != cid]

    save_state(doc_id, state)


def record_content_read(
    doc_id: str, tab_ids: list[str], revision_id: str, *,
    limited_tab_ids: list[str] = (),
) -> None:
    """Record exposed tab content from one native snapshot.

    Tabs in ``limited_tab_ids`` were read with named omissions (content the
    Markdown cannot show); they get limited coverage, never complete coverage.
    """
    if not isinstance(revision_id, str) or not revision_id:
        return
    state = load_state(doc_id) or DocState()
    for tab_id in tab_ids:
        if isinstance(tab_id, str) and tab_id:
            if tab_id in limited_tab_ids:
                state.read_revision_ids.pop(tab_id, None)
                state.limited_read_revision_ids[tab_id] = revision_id
            else:
                state.limited_read_revision_ids.pop(tab_id, None)
                state.read_revision_ids[tab_id] = revision_id
    save_state(doc_id, state)


def record_content_write(
    doc_id: str, *, input_revision_id: str, acknowledged_revision_id: str,
    replaced_tab_ids: list[str] | None = None, rebased: bool = False,
    image_reference_ids: dict[str, str] | None = None,
    change_info=None, document_tab_ids: list[str] | None = None,
) -> None:
    """Carry known content through an acknowledged, revision-pinned write.

    A non-rebased tab replacement exposes the content sent by the caller.
    Rebased recovery may retain unseen foreign content and cannot advance reads.
    An uncertain write or sampled Drive version supplies no acknowledgement.
    """
    if not isinstance(acknowledged_revision_id, str):
        acknowledged_revision_id = ""
    state = load_state(doc_id) or DocState()
    _carry_revision(state, change_info, input_revision_id,
                    acknowledged_revision_id, rebased, document_tab_ids)
    if not acknowledged_revision_id:
        save_state(doc_id, state)
        return
    if not rebased and isinstance(input_revision_id, str) and input_revision_id:
        state.read_revision_ids, state.limited_read_revision_ids = (
            {tab_id: (acknowledged_revision_id if revision == input_revision_id
                      else revision)
             for tab_id, revision in known.items()}
            for known in (state.read_revision_ids,
                          state.limited_read_revision_ids))
    if not rebased and image_reference_ids:
        state.image_reference_ids = {
            original: image_reference_ids.get(current, current)
            for original, current in state.image_reference_ids.items()
        }
        state.image_reference_ids.update(image_reference_ids)
    if not rebased:
        # A replacement writes exactly the caller's Markdown: complete coverage.
        for tab_id in replaced_tab_ids or []:
            if isinstance(tab_id, str) and tab_id:
                state.limited_read_revision_ids.pop(tab_id, None)
                state.read_revision_ids[tab_id] = acknowledged_revision_id
    save_state(doc_id, state)


def record_revision_write(
    doc_id: str, change_info, input_revision_id: str,
    acknowledged_revision_id: str,
) -> None:
    """Record a pinned write for the edit notice only, not as content read."""
    state = load_state(doc_id) or DocState()
    _carry_revision(state, change_info, input_revision_id,
                    acknowledged_revision_id)
    save_state(doc_id, state)


def require_content_baseline(
    doc_id: str, tab_ids: list[str], revision_id: str, *, force: bool = False,
    accept_limited: bool = False, omitted: str = "",
) -> None:
    """Require tab exposure at the exact revision about to be written.

    A read that named omitted native content counts only when
    ``accept_limited`` says the write keeps it (a targeted insertion) or the
    caller consented to discard it (``--allow-lossy``).
    """
    from gdoc.util import GdocError

    if not isinstance(revision_id, str) or not revision_id:
        raise GdocError("missing document revision; refusing an unpinned write", 3)
    if force:
        return
    state = load_state(doc_id) or DocState()
    for tab_id in tab_ids:
        complete = state.read_revision_ids.get(tab_id)
        limited = state.limited_read_revision_ids.get(tab_id)
        if complete == revision_id or (limited == revision_id and accept_limited):
            continue
        if limited == revision_id:
            raise GdocError(
                "the last read of the selected tab left out native content"
                + (f" ({omitted})" if omitted else "")
                + ". Pass --allow-lossy to discard it, or use targeted edits "
                "to keep it.", exit_code=3,
            )
        if not (complete or limited):
            raise GdocError(
                "no complete read baseline for the selected tab. Run 'gdoc cat' "
                "with the same --tab and without --max-bytes/--no-images, "
                "or use --force to intentionally overwrite.", exit_code=3,
            )
        raise GdocError(
            "doc changed since last read. Read the selected tab again, "
            "or use --force to intentionally overwrite.", exit_code=3,
        )
