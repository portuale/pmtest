"""Backlog #1355: malformed `profiles/updates` lines are reported.

Portage 327efffc9 (the atlas's pinned tree): `parse_updates`
(`lib/portage/update.py`) reports a line whose first word is neither
`move` nor `slotmove` as `ERROR: Update type not recognized '<line>'`, a
`move`/`slotmove` with the wrong argument count as
`ERROR: Update command invalid '<line>'`, and a well-shaped directive
whose atom or slot is invalid as
`ERROR: Malformed update entry '<line>'`. `_do_global_updates`
(`lib/portage/_global_updates.py`) writes each to stderr, keeps the valid
directives, and the run continues with rc 0. The atlas scenario
`g20_badline` (2026-12-24) recorded the three lines from Portage while
portuale printed nothing.

The opposite keeps a valid updates file silent.

Temporary roots and a generated repository. The oracle is the exit
status, the error lines and the installed database.
"""

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG = f"{CATEGORY}/p1073qt"


def _write_updates(tmp_path, text):
    updates = tmp_path / "repo/profiles/updates/1Q-2026"
    updates.parent.mkdir(parents=True, exist_ok=True)
    updates.write_text(text)


def test_malformed_updates_lines_are_reported_and_merge_continues(
    tmp_path, emerge_binary
):
    root, env = _scenario(tmp_path)
    _write_updates(
        tmp_path,
        "move dev-libs/a\n"
        "rename dev-libs/a dev-libs/b\n"
        "slotmove dev-libs/a 0 1/2\n",
    )

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    assert "ERROR: Update command invalid 'move dev-libs/a'" in out, out
    assert "ERROR: Update type not recognized 'rename dev-libs/a dev-libs/b'" in out, out
    assert "ERROR: Malformed update entry 'slotmove dev-libs/a 0 1/2'" in out, out
    assert _installed(root, "p1073qt-1"), out


def test_valid_updates_file_reports_no_error(tmp_path, emerge_binary):
    """Opposite: valid `move` directives print no `ERROR:` line."""
    root, env = _scenario(tmp_path)
    _write_updates(tmp_path, "move dev-libs/a dev-libs/b\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    assert "ERROR:" not in out, out
    assert _installed(root, "p1073qt-1"), out
