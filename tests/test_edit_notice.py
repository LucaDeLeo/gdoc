"""The "edited outside gdoc" notice, through real commands on a fake Google Doc.

Google moves a Doc's revision at once for text and comments, but tells Drive
(version, modifiedTime, lastModifyingUser) seconds to minutes later. The fake keeps
the two apart: Drive learns of a change only at ``drive_catches_up()``.
"""

from datetime import datetime, timezone

import pytest

from gdoc.cli import run_argv
from gdoc.notify import pre_flight
from gdoc.state import (
    DocState,
    load_state,
    record_content_write,
    save_state,
    update_state_after_command,
)
from gdoc.util import DOC_MIME, SPREADSHEET_MIME, GdocError, account_context

DOC = "doc1"
FIRM = "edited outside gdoc"
SOFT = "text may have been edited outside gdoc too"
VERSION_ONLY = "may have been changed outside gdoc"


def _stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class FakeGoogle:
    def __init__(self, mime=DOC_MIME):
        self.mime = mime
        self.rev, self.version = 1, 5
        self.modified, self.user = "2026-01-01T00:00:00.000Z", "JP"
        self.pending = None
        self.comments = {}
        self.revision_error = None

    # What people and gdoc do to the document.
    def change(self, user="JP"):
        self.rev += 1
        self.pending = (_stamp(datetime.now(timezone.utc)), user)
        return self.get_revision_id(DOC)

    def drive_catches_up(self):
        self.version += 1
        if self.pending:
            (self.modified, self.user), self.pending = self.pending, None

    def touch_comment(self, comment_id, **fields):
        comment = self.comments.setdefault(comment_id, {
            "id": comment_id, "content": "hi", "resolved": False, "replies": [],
        })
        comment.update(fields, modifiedTime=self.change() and self.pending[0])
        return comment

    # What gdoc's API layer returns.
    def get_revision_id(self, doc_id):
        if self.revision_error:
            raise self.revision_error
        return f"r{self.rev}"

    def get_file_version(self, doc_id):
        return {"version": self.version, "modifiedTime": self.modified,
                "mimeType": self.mime,
                "lastModifyingUser": {"displayName": self.user}}

    def get_file_info(self, doc_id):
        return {"name": "Doc", "owners": []}

    def list_comments(self, doc_id, start_modified_time="", include_deleted=False,
                      **_):
        return [c for c in self.comments.values()
                if c["modifiedTime"] > start_modified_time
                and (include_deleted or not c.get("deleted"))]

    def create_comment(self, doc_id, content, quote=""):
        return self.touch_comment(f"c{len(self.comments) + 1}", content=content)

    def create_reply(self, doc_id, comment_id, content="", action=""):
        resolved = {"resolve": True, "reopen": False}.get(
            action, self.comments[comment_id]["resolved"])
        comment = self.touch_comment(comment_id, resolved=resolved)
        reply = {"id": f"reply{self.rev}", "content": content, "action": action,
                 "createdTime": comment["modifiedTime"]}
        comment["replies"].append(reply)
        return reply

    def delete_comment(self, doc_id, comment_id):
        self.touch_comment(comment_id, deleted=True)


def _install(monkeypatch, fake):
    for module, names in {
        "docs": ["get_revision_id"],
        "drive": ["get_file_version", "get_file_info"],
        "comments": ["list_comments", "create_comment", "create_reply",
                     "delete_comment"],
    }.items():
        for name in names:
            monkeypatch.setattr(f"gdoc.api.{module}.{name}", getattr(fake, name))
    return fake


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr("gdoc.util.get_default_account", lambda: None)
    return _install(monkeypatch, FakeGoogle())


@pytest.fixture
def gdoc(capsys):
    """Run one gdoc command and return its stderr."""
    def run(*argv):
        assert run_argv([*argv], check_updates=False) == 0
        return capsys.readouterr().err
    return run


def _write(google, input_revision=None, during=lambda: None, **details):
    """A pinned write: pre-flight, read, batchUpdate, record, save state."""
    info = pre_flight(DOC, quiet=details.pop("quiet", False))
    during()
    input_revision = google.get_revision_id(DOC)
    ack = google.change()
    record_content_write(
        DOC, input_revision_id=input_revision, acknowledged_revision_id=ack,
        change_info=info, **details,
    )
    update_state_after_command(DOC, info, command="edit", quiet=info is None,
                               command_version=google.version)


def test_outside_edit_is_reported_before_drive_notices(google, gdoc):
    gdoc("comments", DOC)
    google.change(user="JP")
    err = gdoc("comments", DOC)
    assert f"✎ {FIRM} (not your own write)" in err
    assert "since last interaction" in err
    google.drive_catches_up()
    assert gdoc("comments", DOC) == ""  # said once, not again when Drive moves


def test_editor_is_named_once_drive_shows_a_newer_change(google, gdoc):
    gdoc("comments", DOC)
    google.change(user="Luca")
    google.drive_catches_up()
    assert f"{FIRM} by Luca (not your own write)" in gdoc("comments", DOC)


def test_editor_is_not_named_from_an_older_change(google, gdoc):
    """Drive still shows gdoc's own write, by gdoc's account."""
    gdoc("comments", DOC)
    _write(google)
    google.drive_catches_up()
    google.change(user="Luca")
    err = gdoc("comments", DOC)
    assert FIRM in err and "JP" not in err and "Luca" not in err


@pytest.mark.parametrize("command", [
    ("comment", DOC, "note"),
    ("reply", DOC, "c1", "answer"),
    ("resolve", DOC, "c1"),
    ("reopen", DOC, "c1"),
    ("delete-comment", DOC, "c1", "--force"),
])
@pytest.mark.parametrize("quiet", [False, True])
def test_own_comment_activity_prints_no_edit_notice(google, gdoc, command, quiet):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    gdoc(*command, *(["--quiet"] if quiet else []))
    assert "✎" not in gdoc("comments", DOC)
    google.drive_catches_up()
    assert "✎" not in gdoc("comments", DOC)


def test_new_doc_prints_no_notice(google, gdoc, monkeypatch):
    monkeypatch.setattr("gdoc.api.drive.create_doc",
                        lambda *a, **k: {"id": DOC, "version": 1})
    monkeypatch.setattr("gdoc.api.docs.set_page_mode",
                        lambda *a: google.change())
    gdoc("new", "Title", "--pageless")
    assert gdoc("comments", DOC) == ""
    google.drive_catches_up()
    assert gdoc("comments", DOC) == ""


def test_rename_prints_no_notice(google, gdoc, monkeypatch):
    monkeypatch.setattr("gdoc.api.drive.rename_file",
                        lambda *a: {"name": "New", "version": google.version})
    gdoc("comments", DOC)
    gdoc("rename", DOC, "New")
    google.drive_catches_up()
    assert gdoc("comments", DOC) == ""


@pytest.mark.parametrize("quiet", [False, True])
def test_own_write_prints_no_notice(google, gdoc, quiet):
    gdoc("comments", DOC)
    _write(google, quiet=quiet)
    assert gdoc("comments", DOC) == ""
    google.drive_catches_up()
    assert gdoc("comments", DOC) == ""


def test_write_without_an_acknowledged_revision_is_not_blamed(google, gdoc):
    gdoc("comments", DOC)
    info = pre_flight(DOC)
    record_content_write(DOC, input_revision_id=google.get_revision_id(DOC),
                         acknowledged_revision_id="", change_info=info)
    google.change()
    update_state_after_command(DOC, info, command="edit")
    assert gdoc("comments", DOC) == ""
    google.change()
    assert FIRM in gdoc("comments", DOC)


def test_edit_that_lands_during_a_write_is_still_reported(google, gdoc):
    gdoc("comments", DOC)
    _write(google, during=google.change)
    assert FIRM in gdoc("comments", DOC)


def test_rebased_write_reports_the_edit_it_was_rebased_onto(google, gdoc):
    gdoc("comments", DOC)
    _write(google, rebased=True)
    assert FIRM in gdoc("comments", DOC)


def test_quiet_write_over_an_unseen_edit_leaves_it_reported(google, gdoc):
    gdoc("comments", DOC)
    google.change()
    _write(google, quiet=True)
    assert FIRM in gdoc("comments", DOC)


def test_quiet_write_from_a_read_revision_is_not_an_unseen_edit(google, gdoc):
    """The sync hooks: an edit is pulled quietly, then the file is pushed."""
    gdoc("comments", DOC)
    google.change()
    state = load_state(DOC)
    state.read_revision_ids = {"t.0": google.get_revision_id(DOC)}
    save_state(DOC, state)
    _write(google, quiet=True, document_tab_ids=["t.0"])
    assert gdoc("comments", DOC) == ""


def test_quiet_write_to_one_tab_leaves_another_tabs_edit_reported(google, gdoc):
    gdoc("comments", DOC)
    google.change()
    state = load_state(DOC)
    state.read_revision_ids = {"t.0": google.get_revision_id(DOC), "t.1": "r1"}
    save_state(DOC, state)
    _write(google, quiet=True, document_tab_ids=["t.0", "t.1"])
    assert FIRM in gdoc("comments", DOC)


@pytest.mark.parametrize("quiet", [False, True])
def test_write_that_failed_partway_is_not_blamed_on_others(google, gdoc, capsys,
                                                           monkeypatch, quiet):
    gdoc("comments", DOC)

    def fail(*a, **k):
        google.change()
        raise GdocError("Partial completion")
    monkeypatch.setattr("gdoc.api.comments.create_comment", fail)
    argv = ["comment", DOC, "note", *(["--quiet"] if quiet else [])]
    assert run_argv(argv, check_updates=False) == 1
    capsys.readouterr()
    err = gdoc("comments", DOC)
    assert "or by a gdoc command that failed partway" in err
    assert "not your own" not in err
    google.change()
    assert f"✎ {FIRM}" in gdoc("comments", DOC)


def test_quiet_comment_survives_a_revision_timeout(google, gdoc, monkeypatch):
    gdoc("comments", DOC)

    def time_out(doc_id):
        raise TimeoutError("timed out")
    monkeypatch.setattr("gdoc.api.docs.get_revision_id", time_out)
    gdoc("comment", DOC, "note", "--quiet")
    assert len(google.comments) == 1


@pytest.mark.parametrize("command", [
    ("cat", DOC),
    ("pull", DOC, "out.md"),
    ("export", DOC, "--format", "pdf", "--out", "out.pdf"),
    ("history", DOC),
])
def test_failed_read_does_not_soften_the_notice(google, gdoc, monkeypatch,
                                                tmp_path, command):
    monkeypatch.chdir(tmp_path)
    gdoc("comments", DOC)

    def fail(*a, **k):
        raise GdocError("API error (503)")
    with monkeypatch.context() as patched:
        for name in ("docs.get_document_with_tabs", "drive.export_doc_bytes",
                     "revisions.list_revisions"):
            patched.setattr(f"gdoc.api.{name}", fail)
        assert run_argv([*command], check_updates=False) == 1
    google.change()
    assert f"✎ {FIRM}" in gdoc("comments", DOC)


def test_comment_made_during_preflight_is_not_a_text_edit(google, gdoc,
                                                          monkeypatch):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    listing = google.list_comments

    def list_then_comment(*a, **k):
        found = listing(*a, **k)
        monkeypatch.setattr("gdoc.api.comments.list_comments", listing)
        google.create_comment(DOC, "meanwhile")
        return found
    monkeypatch.setattr("gdoc.api.comments.list_comments", list_then_comment)
    gdoc("comments", DOC)
    err = gdoc("comments", DOC)
    assert SOFT in err and "✎ edited" not in err


def test_write_by_a_parallel_gdoc_is_not_an_outside_edit(google, gdoc):
    gdoc("comments", DOC)
    reader = pre_flight(DOC)
    _write(google)
    update_state_after_command(DOC, reader, command="comments")
    assert gdoc("comments", DOC) == ""


@pytest.mark.parametrize("activity", ["new", "resolve", "content", "delete"])
def test_outside_comment_activity_softens_the_notice(google, gdoc, activity):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    if activity == "new":
        google.create_comment(DOC, "second")
    elif activity == "resolve":
        google.create_reply(DOC, "c1", action="resolve")
    elif activity == "content":
        google.touch_comment("c1", content="reworded")
    else:
        google.delete_comment(DOC, "c1")
    err = gdoc("comments", DOC)
    assert SOFT in err and "✎ edited" not in err
    assert ("💬" in err) == (activity == "new")


@pytest.mark.parametrize("command", [
    ("comment", DOC, "note"), ("reply", DOC, "c1", "answer"),
    ("resolve", DOC, "c1"),
])
def test_own_comment_activity_does_not_soften_an_outside_edit(google, gdoc, command):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    gdoc(*command)
    google.change()
    assert f"✎ {FIRM}" in gdoc("comments", DOC)


def test_only_outside_replies_are_new(google, gdoc):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    gdoc("reply", DOC, "c1", "mine")
    assert gdoc("comments", DOC) == ""
    google.create_reply(DOC, "c1", "theirs")
    err = gdoc("comments", DOC)
    assert "↩ new reply on #c1" in err and SOFT in err


@pytest.mark.parametrize("command", [
    ("comment", DOC, "note"), ("reply", DOC, "c1", "answer"),
    ("resolve", DOC, "c1"), ("delete-comment", DOC, "c1", "--force"),
])
def test_quiet_comment_leaves_an_unseen_edit_reported(google, gdoc, command):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    google.change()
    gdoc(*command, "--quiet")
    assert SOFT in gdoc("comments", DOC)  # its own comment moved it as well
    assert gdoc("comments", DOC) == ""


def test_comment_after_a_failed_lookup_keeps_an_unseen_edit(google, gdoc,
                                                            monkeypatch):
    """Pre-flight couldn't read the revision, so the edit was never shown."""
    gdoc("comments", DOC)
    google.change()
    google.revision_error = GdocError("API error (503)")
    create = google.create_comment

    def recover(*a, **k):
        google.revision_error = None
        return create(*a, **k)
    monkeypatch.setattr("gdoc.api.comments.create_comment", recover)
    gdoc("comment", DOC, "note")
    assert SOFT in gdoc("comments", DOC)


@pytest.mark.parametrize("deleted", [False, True])
def test_quiet_read_does_not_hide_that_comments_changed(google, gdoc, deleted):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    google.touch_comment("c1", deleted=deleted)
    gdoc("comments", DOC, "--quiet")
    err = gdoc("comments", DOC)
    assert SOFT in err and "✎ edited" not in err


def test_repeated_unacknowledged_writes_are_not_blamed(google, gdoc):
    gdoc("comments", DOC)
    for _ in range(2):
        info = pre_flight(DOC)
        record_content_write(DOC, input_revision_id=google.get_revision_id(DOC),
                             acknowledged_revision_id="", change_info=info)
        google.change()
        update_state_after_command(DOC, info, command="edit")
    assert gdoc("comments", DOC) == ""


def test_new_reply_line_quotes_the_outside_reply(google, gdoc):
    google.create_comment(DOC, "first")
    gdoc("comments", DOC)
    google.create_reply(DOC, "c1", "theirs")
    gdoc("reply", DOC, "c1", "mine", "--quiet")
    err = gdoc("comments", DOC)
    assert '"theirs"' in err and "mine" not in err


def test_spreadsheet_keeps_the_version_comparison(google, gdoc):
    google.mime = SPREADSHEET_MIME
    google.revision_error = AssertionError("a spreadsheet has no Docs revision")
    gdoc("comments", DOC)
    google.drive_catches_up()
    err = gdoc("comments", DOC)
    assert f"✎ {VERSION_ONLY} (v5 → v6)" in err


@pytest.mark.parametrize("error", [
    GdocError("Google Docs API is disabled"), TimeoutError("timed out"),
])
def test_unreadable_revision_falls_back_to_the_version(google, gdoc, error):
    gdoc("comments", DOC)
    google.revision_error = error
    assert gdoc("comments", DOC) == ""
    google.drive_catches_up()
    assert VERSION_ONLY in gdoc("comments", DOC)
    google.revision_error = None
    assert gdoc("comments", DOC) == ""


class TestStateFromOlderGdoc:
    def _old_state(self, **fields):
        save_state(DOC, DocState(last_seen="2026-01-01T00:00:00.000000Z",
                                 last_comment_check="2026-01-01T00:00:00.000000Z",
                                 **fields))

    def test_moved_version_is_only_a_hint(self, google, gdoc):
        self._old_state(last_version=4)
        err = gdoc("comments", DOC)
        assert VERSION_ONLY in err and FIRM not in err
        google.change()
        assert FIRM in gdoc("comments", DOC)

    def test_unmoved_version_is_silent(self, google, gdoc):
        self._old_state(last_version=5)
        assert gdoc("comments", DOC) == ""

    def test_current_read_shows_nothing_changed(self, google, gdoc):
        self._old_state(last_version=4, read_revision_ids={"t.0": "r1"})
        assert gdoc("comments", DOC) == ""


class TestAccounts:
    @pytest.fixture(autouse=True)
    def _own_ids(self, google, monkeypatch):
        """Revision IDs differ per user for one and the same revision."""
        from gdoc.util import resolve_account

        monkeypatch.setattr(
            "gdoc.api.docs.get_revision_id",
            lambda doc_id: f"{resolve_account()}-r{google.rev}")
        monkeypatch.setattr(google, "get_revision_id",
                            lambda doc_id: f"{resolve_account()}-r{google.rev}")

    def _as(self, account, gdoc):
        with account_context(account):
            return gdoc("comments", DOC)

    def test_switching_is_not_an_edit(self, google, gdoc):
        self._as("a", gdoc)
        google.drive_catches_up()
        assert self._as("b", gdoc) == ""
        assert self._as("a", gdoc) == ""

    def test_each_account_hears_of_an_edit(self, google, gdoc):
        self._as("a", gdoc)
        self._as("b", gdoc)
        google.change()
        assert FIRM in self._as("a", gdoc)
        assert FIRM in self._as("b", gdoc)

    def test_each_account_hears_that_comments_changed(self, google, gdoc):
        self._as("a", gdoc)
        self._as("b", gdoc)
        google.create_comment(DOC, "outside")
        for account in ("a", "b"):
            err = self._as(account, gdoc)
            assert SOFT in err and "✎ edited" not in err

    def test_write_by_one_account_is_not_an_edit_to_the_other(self, google, gdoc):
        self._as("a", gdoc)
        with account_context("b"):
            _write(google)
        assert self._as("a", gdoc) == ""


def test_suggestion_decision_and_nest_record_their_revision(google, gdoc):
    """Writes that show no content still carry the notice's baseline."""
    from gdoc.state import record_revision_write

    gdoc("comments", DOC)
    info = pre_flight(DOC)
    before = google.get_revision_id(DOC)
    record_revision_write(DOC, info, before, google.change())
    update_state_after_command(DOC, info, command="nest")
    assert load_state(DOC).read_revision_ids == {}
    assert gdoc("comments", DOC) == ""


@pytest.mark.parametrize("moved", ["version", "revision"])
def test_edit_warning_follows_the_revision(google, gdoc, monkeypatch, moved):
    """`edit` warns about a changed doc on the same signal as the notice."""
    gdoc("comments", DOC)
    google.drive_catches_up() if moved == "version" else google.change()

    def stop(*a, **k):
        raise GdocError("stop here")
    monkeypatch.setattr("gdoc.api.docs.get_document_with_tabs", stop)
    import contextlib
    import io
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert run_argv(["edit", DOC, "old", "new"], check_updates=False) == 1
    assert ("WARN: doc changed since last interaction" in err.getvalue()) == (
        moved == "revision")
