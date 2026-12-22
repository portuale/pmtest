"""Backlog #1106: in a cross-root plan a run-time `:=` ring merges.

`p1106a` and `p1106b` name each other in `RDEPEND` with `:=`. With `ROOT`
other than `/` the two are merged as a group.

Oracle: Portage 3.0.84 on the same tree and `ROOT` plans both rows with rc 0;
every edge of such a plan is `cross` (`depgraph._cross`), and
`DepPriorityNormalRange._ignore_runtime` then relaxes `runtime_slot_op`.
"""

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _scenario,
)


def test_a_cross_root_run_time_slot_operator_ring_merges(emerge_binary, tmp_path):
    _root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1106a", "1", f"{CATEGORY}/p1106b:=")
    _ebuild(repo, "p1106b", "1", f"{CATEGORY}/p1106a:=")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "-p", f"{CATEGORY}/p1106a")
    assert rc == 0, out
    assert f"{CATEGORY}/p1106a-1" in out and f"{CATEGORY}/p1106b-1" in out, out
    assert "circular dependencies:" not in out, out
