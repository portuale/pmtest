"""Backlog #1264: `--usepkg` keeps the old child to fit a stale consumer
binary instead of taking the newer child and building the parent.

Expected behaviour, from Portage 3.0.84 `_slot_conflict_backtrack_abi` /
`_slot_operator_update_probe` / `_slot_operator_update_backtrack`
(`lib/_emerge/depgraph.py`) and the atlas fixture `g11_slotbt bins_bare` run
with `/usr/bin/emerge`: the requested `dev-libs/b-2` (0/2) wins, and
`dev-libs/a-1` is built from its ebuild rather than its stale binary built
against `dev-libs/b:0/1=`. A matching newer binary remains takeable.
"""

import pytest

from test_1263_slot_change_builds_stale_binary_consumer import (
    _rows,
    _scenario,
)


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_new_child_wins_and_parent_builds_from_its_ebuild(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, installed_b=False)
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg",
        "dev-libs/a", "dev-libs/b",
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    assert "dev-libs/b-2" in rows[0] and rows[0].startswith("[ebuild"), out
    assert "dev-libs/b-1" not in out, out
    assert rows[1].startswith("[ebuild") and "dev-libs/a-1" in rows[1], out
    assert "[binary" not in out, out
    assert "WARNING" not in out, out
    assert "skipped due to a dependency conflict" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_matching_newer_binary_is_still_used(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, installed_b=False, binary_depend="dev-libs/b:0/2=")
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg",
        "dev-libs/a", "dev-libs/b",
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    assert "dev-libs/b-2" in rows[0] and rows[0].startswith("[ebuild"), out
    assert rows[1].startswith("[binary") and "dev-libs/a-1" in rows[1], out
    assert "WARNING" not in out, out
