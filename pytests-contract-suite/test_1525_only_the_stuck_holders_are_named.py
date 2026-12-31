"""Charter property 5: the command that lets a held update move names only the packages that cannot
follow it. Root `a826mix`: `p573virt` cannot follow `p569prov`; the `p698*` holders can."""

import re

import pytest

from test_plan_world import _run_826


@pytest.mark.parametrize("solver", [False, True], ids=["default", "pubgrub"])
def test_1525_a_follower_is_not_named_as_blocking(emerge_binary, fixture_env, tmp_path, solver):
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "a826mix", "@world", kept=True)
    assert run.returncode == 0, (run.stdout, run.stderr)
    commands = re.findall(r"emerge --unmerge (.*)", run.stdout)
    assert commands == ["dev-libs/p573virt"], run.stdout
