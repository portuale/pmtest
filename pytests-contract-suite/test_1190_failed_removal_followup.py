"""Backlog #1190: follow-ups of a failed removal are reported.

A removal made to fail by taking the write permission off the installed VDB
entry (as in test_1181): `emerge` exits 1 and the blocked package stays
installed. This checks the two paths #1181 left unchecked:

- `emerge --resume` after that failure finishes the removal, leaving the
  blocker owner installed and the blocked package gone (charter property 1).
- `mrg --remote-hostname ... --unmerge` and a remote plan's `[uninstall]` row
  report the failed unmerge (exit non-zero, name the package, keep it
  installed).
"""

import os

import pytest

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)
from test_1075_remote_plan_executes_uninstall_rows import _install, _remote_update
from test_1167_remote_unmerge import _mrg, _setup as _remote_setup
from test_1176_blockers_stop_a_real_run import APP, OLD, _setup as _blocker_setup

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores the missing write permission"
)


def test_resume_after_a_failed_removal_finishes_the_removal(
    emerge_binary, tmp_path
):
    ebuilds = [("app", "1", {"RDEPEND": "!c/p1176old"}), ("old", "1", {})]
    root, env = _blocker_setup(emerge_binary, tmp_path, ebuilds, ["old-1"])
    entry = root / "var/db/pkg" / CATEGORY / "p1176old-1"
    entry.chmod(0o555)
    try:
        rc, out = _emerge(emerge_binary, env, APP)
    finally:
        entry.chmod(0o755)
    assert rc == 1, out
    assert f"Failed to unmerge {OLD}-1" in out, out
    assert _installed(root, "p1176app-1"), out
    assert _installed(root, "p1176old-1"), out

    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend", "--verbose")
    assert rc == 0, plan
    assert "It seems we have nothing to resume" not in plan, plan
    assert "p1176old-1" in plan and "uninstall" in plan, plan

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert _installed(root, "p1176app-1"), out
    assert not _installed(root, "p1176old-1"), out


def test_remote_unmerge_reports_a_failed_unmerge(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _remote_setup(emerge_binary, tmp_path)
    entry = client / "var/db/pkg" / CATEGORY / "p1167hooks-1"
    entry.chmod(0o555)
    try:
        rc, stdout, out = _mrg(
            mrg_binary, env, tmp_path, client, "--unmerge",
            f"{CATEGORY}/p1167hooks",
        )
    finally:
        entry.chmod(0o755)
    assert rc == 1, out
    assert f"!!! Remote {CATEGORY}/p1167hooks-1: unmerge failed" in stdout, out
    assert f"mrg: client unmerge of {CATEGORY}/p1167hooks-1 failed" in out, out
    assert _installed(client, "p1167hooks-1"), out


def test_remote_plan_reports_a_failed_uninstall_row(
    emerge_binary, mrg_binary, tmp_path
):
    root, env = _scenario(tmp_path)
    _install(emerge_binary, env, ["p1073qt-1", "p1073sens-1"])
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073qt\n")
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
        f"={CATEGORY}/p1073qt-2",
    )
    assert rc == 0, out
    entry = root / "var/db/pkg" / CATEGORY / "p1073sens-1"
    entry.chmod(0o555)
    try:
        run = _remote_update(
            mrg_binary, env, tmp_path, root, tmp_path / "cfg"
        )
    finally:
        entry.chmod(0o755)
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert f"!!! Remote {CATEGORY}/p1073sens-1: unmerge failed" in run.stdout, out
    assert f"mrg: client unmerge of {CATEGORY}/p1073sens-1 failed" in out, out
    assert _installed(root, "p1073sens-1"), out
    assert _installed(root, "p1073qt-2"), out
