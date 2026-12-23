"""Backlog #1181: a removal that fails ends the run with an error.

A failed `[uninstall]` row was dropped on the way to the end of the run: the
package stayed installed beside the one that blocks it, and `emerge` printed
nothing and returned 0. Portage 3.0.84 reports the failed task and returns 1
(`_emerge/Scheduler.py`, `_do_merge_exit`). A dying `pkg_prerm` does not fail
an unmerge in either manager (`dbapi/vartree.py`, `dblink.unmerge`), so the
removal is made to fail here by taking the write permission off the installed
entry.

The removal follows the merge it belongs to in every order, so that merge has
already landed when it fails.

Temporary roots and a generated repository. The oracle is the exit status, the
output and the installed database.
"""

import os

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed
from test_1176_blockers_stop_a_real_run import APP, OLD, _binpkgs, _setup

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores the missing write permission"
)

FLAGS = {
    "serial": [],
    "keep_going": ["--keep-going"],
    "jobs": ["--jobs=2"],
    "jobs_keep_going": ["--jobs=2", "--keep-going"],
    "usepkg": ["--usepkg"],
}


@pytest.mark.parametrize("flags", FLAGS)
@pytest.mark.parametrize("blocker", ["!!", "!"])
def test_a_failed_removal_fails_the_run(emerge_binary, tmp_path, blocker, flags):
    ebuilds = [("app", "1", {"RDEPEND": f"{blocker}c/p1176old"}), ("old", "1", {})]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["old-1"])
    if flags == "usepkg":
        _binpkgs(emerge_binary, env, APP)
    entry = root / "var/db/pkg" / CATEGORY / "p1176old-1"
    entry.chmod(0o555)
    try:
        rc, out = _emerge(emerge_binary, env, *FLAGS[flags], APP)
    finally:
        entry.chmod(0o755)
    assert rc == 1, out
    assert f"Failed to unmerge {OLD}-1" in out, out
    assert _installed(root, "p1176old-1"), out
    assert _installed(root, "p1176app-1"), out
    assert APP in (root / "var/lib/portage/world").read_text(), out
