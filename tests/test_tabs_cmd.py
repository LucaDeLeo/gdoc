"""Tests for the `gdoc tabs`, `gdoc add-tab` and `gdoc rename-tab` subcommands."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from gdoc.cli import cmd_add_tab, cmd_rename_tab, cmd_tabs
from gdoc.notify import ChangeInfo
from gdoc.util import GdocError


@pytest.fixture(autouse=True)
def _doc_mime(doc_mime):
    """Keep spreadsheet detection on the Docs path for this module."""


def _make_args(**overrides):
    defaults = {
        "command": "tabs",
        "doc": "abc123",
        "json": False,
        "verbose": False,
        "plain": False,
        "quiet": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _tab(id, title, index=0, level=0, body=None):
    return {
        "id": id, "title": title, "index": index,
        "nesting_level": level, "body": body or {},
    }


class TestTabsTerse:
    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_single_tab(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = [_tab("t1", "Tab 1")]
        rc = cmd_tabs(_make_args())
        assert rc == 0
        out = capsys.readouterr().out
        assert "t1\tTab 1" in out

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_multiple_tabs(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = [_tab("t1", "First"), _tab("t2", "Second")]
        rc = cmd_tabs(_make_args())
        assert rc == 0
        out = capsys.readouterr().out
        assert "t1\tFirst" in out
        assert "t2\tSecond" in out

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_nested_indentation(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = [
            _tab("t1", "Parent", level=0),
            _tab("t2", "Child", level=1),
        ]
        rc = cmd_tabs(_make_args())
        assert rc == 0
        lines = capsys.readouterr().out.strip().split("\n")
        assert lines[0] == "t1\tParent"
        assert lines[1] == "  t2\tChild"

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_empty_tabs(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = []
        rc = cmd_tabs(_make_args())
        assert rc == 0
        out = capsys.readouterr().out
        assert "No tabs." in out


class TestTabsJson:
    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_json_output(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = [_tab("t1", "Tab 1", index=0, level=0)]
        rc = cmd_tabs(_make_args(json=True))
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["ok"] is True
        assert len(data["tabs"]) == 1
        assert data["tabs"][0] == {
            "id": "t1", "title": "Tab 1", "index": 0, "nesting_level": 0,
        }

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_json_no_body(self, _svc, mock_tabs, _pf, _update, capsys):
        """JSON output should not include body content."""
        mock_tabs.return_value = [
            _tab("t1", "Tab 1", body={"content": [{"paragraph": {}}]}),
        ]
        rc = cmd_tabs(_make_args(json=True))
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert "body" not in data["tabs"][0]


class TestTabsVerbose:
    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_verbose_output(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = [_tab("t1", "Tab 1", index=0, level=0)]
        rc = cmd_tabs(_make_args(verbose=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "t1\tTab 1\tindex=0\tlevel=0" in out


class TestTabsPlain:
    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_plain_output(self, _svc, mock_tabs, _pf, _update, capsys):
        mock_tabs.return_value = [_tab("t1", "Tab 1")]
        rc = cmd_tabs(_make_args(plain=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "t1\tTab 1" in out

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.get_document_tabs")
    @patch("gdoc.api.docs.get_docs_service")
    def test_plain_empty(self, _svc, mock_tabs, _pf, _update, capsys):
        """Plain mode prints nothing for empty tabs (no 'No tabs.' message)."""
        mock_tabs.return_value = []
        rc = cmd_tabs(_make_args(plain=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert out == ""


class TestTabsErrors:
    def test_invalid_doc_id(self):
        args = _make_args(doc="!!invalid!!")
        with pytest.raises(GdocError) as exc_info:
            cmd_tabs(args)
        assert exc_info.value.exit_code == 3


class TestTabsAwareness:
    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.notify.pre_flight")
    @patch("gdoc.api.docs.get_document_tabs", return_value=[])
    @patch("gdoc.api.docs.get_docs_service")
    def test_preflight_and_state_update(self, _svc, _tabs, mock_pf, mock_update):
        change_info = ChangeInfo(current_version=5)
        mock_pf.return_value = change_info
        rc = cmd_tabs(_make_args())
        assert rc == 0
        mock_pf.assert_called_once_with("abc123", quiet=False)
        mock_update.assert_called_once_with(
            "abc123", change_info, command="tabs", quiet=False,
        )


# ── add-tab command ──────────────────────────────────────────────


def _make_add_tab_args(**overrides):
    defaults = {
        "command": "add-tab",
        "doc": "abc123",
        "title": "New Tab",
        "json": False,
        "verbose": False,
        "plain": False,
        "quiet": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


_ADD_TAB_RESULT = {"tabId": "t99", "title": "New Tab", "index": 2}


class TestAddTab:
    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.api.drive.get_file_version", return_value={"version": 10})
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.add_tab", return_value=_ADD_TAB_RESULT)
    @patch("gdoc.api.docs.get_docs_service")
    def test_add_tab_terse(self, _svc, mock_add, _pf, _ver, _update, capsys):
        rc = cmd_add_tab(_make_add_tab_args())
        assert rc == 0
        out = capsys.readouterr().out
        assert "t99\tNew Tab" in out
        # Clickable URL is now part of the default output.
        assert "https://docs.google.com/document/d/abc123/edit?tab=t99" in out
        mock_add.assert_called_once_with("abc123", "New Tab")

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.api.drive.get_file_version", return_value={"version": 10})
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.add_tab", return_value=_ADD_TAB_RESULT)
    @patch("gdoc.api.docs.get_docs_service")
    def test_add_tab_json(self, _svc, _add, _pf, _ver, _update, capsys):
        rc = cmd_add_tab(_make_add_tab_args(json=True))
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["ok"] is True
        assert data["id"] == "t99"
        assert data["title"] == "New Tab"
        assert data["index"] == 2
        assert data["doc_id"] == "abc123"
        assert data["url"] == (
            "https://docs.google.com/document/d/abc123/edit?tab=t99"
        )

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.api.drive.get_file_version", return_value={"version": 10})
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.add_tab", return_value=_ADD_TAB_RESULT)
    @patch("gdoc.api.docs.get_docs_service")
    def test_add_tab_verbose(self, _svc, _add, _pf, _ver, _update, capsys):
        rc = cmd_add_tab(_make_add_tab_args(verbose=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "Added tab: New Tab" in out
        assert "ID: t99" in out
        assert "Index: 2" in out
        assert "URL: https://docs.google.com/document/d/abc123/edit?tab=t99" in out

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.api.drive.get_file_version", return_value={"version": 10})
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.add_tab", return_value=_ADD_TAB_RESULT)
    @patch("gdoc.api.docs.get_docs_service")
    def test_add_tab_plain(self, _svc, _add, _pf, _ver, _update, capsys):
        rc = cmd_add_tab(_make_add_tab_args(plain=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "id\tt99" in out
        assert "title\tNew Tab" in out
        assert "index\t2" in out
        assert (
            "url\thttps://docs.google.com/document/d/abc123/edit?tab=t99"
            in out
        )

    @patch("gdoc.state.update_state_after_command")
    @patch("gdoc.api.drive.get_file_version", return_value={"version": 10})
    @patch("gdoc.notify.pre_flight")
    @patch("gdoc.api.docs.add_tab", return_value=_ADD_TAB_RESULT)
    @patch("gdoc.api.docs.get_docs_service")
    def test_add_tab_preflight(self, _svc, _add, mock_pf, _ver, mock_update):
        change_info = ChangeInfo(current_version=7)
        mock_pf.return_value = change_info
        rc = cmd_add_tab(_make_add_tab_args())
        assert rc == 0
        mock_pf.assert_called_once_with("abc123", quiet=False)
        mock_update.assert_called_once_with(
            "abc123", change_info, command="add-tab", quiet=False,
            command_version=10, command_revision="",
        )

    @patch("gdoc.api.docs.get_docs_service")
    @patch("gdoc.notify.pre_flight", return_value=None)
    @patch("gdoc.api.docs.add_tab")
    def test_add_tab_api_error(self, mock_add, _pf, _svc):
        mock_add.side_effect = GdocError("Document not found: abc123")
        with pytest.raises(GdocError, match="Document not found"):
            cmd_add_tab(_make_add_tab_args())


# ── rename-tab command ───────────────────────────────────────────


def _make_rename_tab_args(**overrides):
    defaults = {
        "command": "rename-tab",
        "doc": "abc123",
        "tab": "Tab 1",
        "title": "Calls",
        "json": False,
        "verbose": False,
        "plain": False,
        "quiet": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


_RENAME_TABS = [
    {"id": "t.0", "title": "Tab 1", "index": 0, "nesting_level": 0,
     "body": {}, "lists": {}},
    {"id": "t.abc", "title": "Notes", "index": 1, "nesting_level": 0,
     "body": {}, "lists": {}},
]
_RENAME_DOC = {"revisionId": "r7", "tabs": [
    {"tabProperties": {"tabId": t["id"], "title": t["title"], "index": t["index"]},
     "documentTab": {"body": {}, "lists": {}}}
    for t in _RENAME_TABS
]}


@pytest.fixture
def rename_mocks(mocker):
    """Mock the API layer for cmd_rename_tab; state is mocked too."""
    return SimpleNamespace(
        tabs=mocker.patch(
            "gdoc.api.docs.get_document_with_tabs", return_value=_RENAME_DOC,
        ),
        rename=mocker.patch("gdoc.api.docs.rename_tab", return_value="r8"),
        pre_flight=mocker.patch("gdoc.notify.pre_flight", return_value=None),
        version=mocker.patch(
            "gdoc.api.drive.get_file_version", return_value={"version": 10},
        ),
        update=mocker.patch("gdoc.state.update_state_after_command"),
    )


class TestRenameTab:
    def test_rename_by_title_terse(self, rename_mocks, capsys):
        rc = cmd_rename_tab(_make_rename_tab_args())
        assert rc == 0
        rename_mocks.rename.assert_called_once_with("abc123", "t.0", "Calls")
        out = capsys.readouterr().out
        assert "t.0\tCalls\t" in out
        assert "https://docs.google.com/document/d/abc123/edit?tab=t.0" in out

    def test_rename_by_id(self, rename_mocks):
        rc = cmd_rename_tab(_make_rename_tab_args(tab="t.abc", title="Log"))
        assert rc == 0
        rename_mocks.rename.assert_called_once_with("abc123", "t.abc", "Log")

    def test_rename_json(self, rename_mocks, capsys):
        rc = cmd_rename_tab(_make_rename_tab_args(json=True))
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["ok"] is True
        assert data["id"] == "t.0"
        assert data["title"] == "Calls"
        assert data["old_title"] == "Tab 1"
        assert data["url"] == (
            "https://docs.google.com/document/d/abc123/edit?tab=t.0"
        )

    def test_rename_plain(self, rename_mocks, capsys):
        rc = cmd_rename_tab(_make_rename_tab_args(plain=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "id\tt.0" in out
        assert "title\tCalls" in out
        assert "old_title\tTab 1" in out

    def test_rename_preflight_and_state(self, rename_mocks):
        change_info = ChangeInfo(current_version=7)
        rename_mocks.pre_flight.return_value = change_info
        rc = cmd_rename_tab(_make_rename_tab_args())
        assert rc == 0
        rename_mocks.pre_flight.assert_called_once_with("abc123", quiet=False)
        # A rename touches no content: the state update is metadata-only,
        # so a current read baseline is carried past our own version bump.
        rename_mocks.update.assert_called_once_with(
            "abc123", change_info, command="rename-tab", quiet=False,
            command_version=10, metadata_only_write=True,
        )

    def test_version_refresh_failure_still_reports_the_rename(
        self, rename_mocks, capsys,
    ):
        rename_mocks.version.side_effect = GdocError("backend error")
        rc = cmd_rename_tab(_make_rename_tab_args())
        assert rc == 0
        rename_mocks.rename.assert_called_once_with("abc123", "t.0", "Calls")
        captured = capsys.readouterr()
        assert "t.0\tCalls\t" in captured.out
        assert "WARN: tab renamed (Tab 1 -> Calls)" in captured.err
        assert "backend error" in captured.err
        # No unverified version is recorded.
        rename_mocks.update.assert_not_called()

    def test_unknown_tab(self, rename_mocks):
        with pytest.raises(GdocError, match="tab not found: Missing") as exc:
            cmd_rename_tab(_make_rename_tab_args(tab="Missing"))
        assert exc.value.exit_code == 3
        rename_mocks.rename.assert_not_called()

    def test_empty_title_rejected(self, rename_mocks):
        with pytest.raises(GdocError, match="cannot be empty") as exc:
            cmd_rename_tab(_make_rename_tab_args(title="   "))
        assert exc.value.exit_code == 3
        rename_mocks.pre_flight.assert_not_called()
        rename_mocks.rename.assert_not_called()


class TestRenameTabBaselines:
    """Real state files: a rename must not cost the read baselines.

    #73 carried Drive-version baselines past its own bump. Under #72 the
    write guard checks read coverage at a Docs revision, so the rename is
    pinned to the revision that coverage names and the coverage moves to
    the acknowledged revision; the Drive-version baseline still follows
    the mv/rename rule.
    """

    def _run(self, mocker, state, preflight_version, post_version,
             acknowledged="r8"):
        from gdoc.state import load_state, save_state

        save_state("abc123", state)
        mocker.patch(
            "gdoc.api.docs.get_document_with_tabs", return_value=_RENAME_DOC,
        )
        rename = mocker.patch("gdoc.api.docs.rename_tab", return_value=acknowledged)
        mocker.patch(
            "gdoc.notify.pre_flight",
            return_value=ChangeInfo(
                current_version=preflight_version,
                last_read_version=state.last_read_version,
            ),
        )
        mocker.patch(
            "gdoc.api.drive.get_file_version",
            return_value={"version": post_version},
        )
        assert cmd_rename_tab(_make_rename_tab_args()) == 0
        return load_state("abc123"), rename

    def test_current_tab_baselines_carry_forward(self, mocker):
        from gdoc.state import DocState

        state = DocState(last_version=7, read_revision_ids={"t.abc": "r7"},
                         limited_read_revision_ids={"t.0": "r7"})
        after, rename = self._run(mocker, state, 7, 8)
        rename.assert_called_once_with("abc123", "t.0", "Calls", revision_id="r7")
        assert after.last_version == 8
        assert after.read_revision_ids == {"t.abc": "r8"}
        assert after.limited_read_revision_ids == {"t.0": "r8"}

    def test_current_whole_doc_baseline_carries_forward(self, mocker):
        from gdoc.state import DocState

        state = DocState(last_version=7, last_read_version=7)
        after, _ = self._run(mocker, state, 7, 8)
        assert after.last_read_version == 8

    def test_stale_coverage_is_not_pinned_or_advanced(self, mocker):
        from gdoc.state import DocState

        # Coverage names an older revision: someone edited since the read.
        state = DocState(
            last_version=7, last_read_version=7, read_revision_ids={"t.abc": "r6"},
        )
        after, rename = self._run(mocker, state, 7, 9)
        rename.assert_called_once_with("abc123", "t.0", "Calls")
        assert after.last_version == 9
        assert after.last_read_version == 7
        assert after.read_revision_ids == {"t.abc": "r6"}
