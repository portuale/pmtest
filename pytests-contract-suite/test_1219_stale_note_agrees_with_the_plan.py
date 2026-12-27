"""Backlog #1219: the stale-binding note names a consumer the plan reinstalls.

Expected behaviour, from Portage 3.0.84 `_slot_operator_unsatisfied_probe` /
`_slot_operator_unsatisfied_backtrack` (`lib/_emerge/depgraph.py`) and the
atlas fixture `g3_slotop` with `--usepkg`: the plan takes the newer binary
`app-misc/p-1-2` built against `dev-libs/c:0/2=`; a consumer the plan
reinstalls is not reported as "not rebuilt" (charter property 5: the message
must agree with the plan). A stale consumer the plan really leaves alone
still gets the note.
"""

import pytest

from test_1218_usepkgonly_installs_newer_binary_consumer import _rows, _scenario


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_plan_reinstalling_the_consumer_has_no_stale_note(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path)
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg", "@world",
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[binary") and "app-misc/p-1-2" in rows[0], out
    assert "not rebuilt" not in out, out
    assert "keep a stale slot-operator binding" not in out, out


def test_unrebuilt_consumer_without_visible_ebuild_is_still_named(emerge_binary, tmp_path):
    """The default solver keeps naming a consumer the plan does not reinstall;
    the same refusal on both solvers is pinned by `test_plan_world.test_768`."""
    env = _scenario(tmp_path, binary_p=False)
    rc, out, rows = _rows(
        emerge_binary, env, "--update", "--deep", "--usepkg", "@world",
    )
    assert rc == 0, out
    assert "not rebuilt" in out, out
    assert "app-misc/p-1: its dependency dev-libs/c:0/1= was built against a sub-slot dev-libs/c-2 does not have" in out, out
    assert not any("app-misc/p-1" in row for row in rows), out
