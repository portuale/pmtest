"""Backlog #1107: the pubgrub solver merges a cross-root run-time `:=` ring too.

Same tree and oracle as `test_1106_cross_root_slot_op_ring.py`.
"""

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _scenario,
)


def test_pubgrub_merges_a_cross_root_run_time_ring(emerge_binary, tmp_path):
    _root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1106a", "1", f"{CATEGORY}/p1106b:=")
    _ebuild(repo, "p1106b", "1", f"{CATEGORY}/p1106a:=")
    write_repo_categories(repo)
    rc, out = _emerge(
        emerge_binary, env, "-p", "--solver=pubgrub", f"{CATEGORY}/p1106a"
    )
    assert rc == 0, out
    assert "circular dependencies:" not in out, out
