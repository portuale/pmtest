"""Backlog #1195: `--usepkgonly=n` is the same as not giving `--usepkgonly`.

Expected behaviour. Output and exit status equal those of the run without the
option, with and without `--usepkg`, with both solvers, and also when the
option overrides `--usepkgonly` from `EMERGE_DEFAULT_OPTS`. The ebuilds are
not left out. Portage does leave them out (`depgraph.py:809` tests only that
the option is present); portuale does not copy that.
"""

import os
import re
import subprocess

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _ebuild, _scenario


@pytest.fixture
def env(tmp_path):
    root, env = _scenario(tmp_path)
    _ebuild(tmp_path / "repo", "p1195", "1")
    write_repo_categories(tmp_path / "repo")
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


def _pretend(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", *args, f"{CATEGORY}/p1195"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    timing = re.compile(r"Dependency resolution took [0-9.]+ s")
    return run.returncode, timing.sub("", run.stdout), run.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["walk", "pubgrub"])
@pytest.mark.parametrize("usepkg", [[], ["--usepkg"]], ids=["plain", "usepkg"])
@pytest.mark.parametrize("defaults", ["", "--usepkgonly"], ids=["argv", "defaults"])
def test_usepkgonly_n_is_like_no_option(emerge_binary, env, solver, usepkg, defaults):
    without = _pretend(emerge_binary, env, *solver, *usepkg)
    assert without[0] == 0, without
    assert f"{CATEGORY}/p1195-1" in without[1], without

    with_n = _pretend(
        emerge_binary,
        dict(env, EMERGE_DEFAULT_OPTS=defaults),
        *solver,
        *usepkg,
        "--usepkgonly=n",
    )

    assert with_n == without
