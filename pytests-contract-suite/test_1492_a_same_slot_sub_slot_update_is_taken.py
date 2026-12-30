"""Charter: packages are up to date. A consumer bound `:=` to the installed provider does not
hold the provider on its old sub-slot when the plan already bumps its revision."""

import pytest
from test_1477_every_held_provider_is_named import _emerge
from test_plan_world import _root_766, _rows_826


@pytest.mark.parametrize("solver", ["", "pubgrub"], ids=["default", "pubgrub"])
def test_1492_the_newer_sub_slot_is_taken_and_the_consumer_rebuilt(
        emerge_binary, fixture_env, tmp_path, solver):
    env = _root_766(fixture_env, tmp_path, "i1492")
    out = _emerge(emerge_binary, env, solver, "--update", "--deep")
    rows = _rows_826(out)
    # A plain upgrade: a child that is merging anyway is not marked as a rebuild.
    assert rows.count("[ebuild     U  ] dev-libs/p1492prov-2 [1]") == 1, out
    assert "p1492prov-1-r1" not in rows, out
    assert rows.count("[ebuild  rR    ] dev-libs/p1492user-1") == 1, out
