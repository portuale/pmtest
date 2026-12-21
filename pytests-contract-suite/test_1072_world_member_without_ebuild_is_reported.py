"""Backlog #1072: a world member that is installed but has no ebuild or binary
any more (its overlay is not configured) is reported, not silently kept.

`p1070cscc-1` is installed and in world; its repository `guru` is not
configured. Portage 3.0.84 keeps the installed instance in the plan (the update
of the other world member still happens, exit 0) and prints, after the plan:

    !!! Problems have been detected with your world file
    !!! Please run emaint --check world

    !!! Ebuilds for the following packages are either all
    !!! masked or don't exist:
    dev-libs/p1070cscc

Charter property 5 (messages help): the user must be told that this package
can no longer be updated or rebuilt. Portage: depgraph.py, _resolve
(`_missing_args`, bug 911180) and display_problems.
"""

import subprocess

import pytest
from test_1070c_installed_build_dep_without_ebuild_does_not_pin import (
    _rows,
    _scenario,
)


@pytest.mark.parametrize("binaries", [False, True])
def test_a_world_member_without_an_ebuild_is_reported(emerge_binary, tmp_path, binaries):
    env = _scenario(tmp_path, binaries)
    extra = ["--usepkg"] if binaries else []
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--newuse", "--with-bdeps=y", *extra, "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "!!! Problems have been detected with your world file" in out, out
    assert "!!! Please run emaint --check world" in out, out
    assert "!!! Ebuilds for the following packages are either all" in out, out
    assert "!!! masked or don't exist:\ndev-libs/p1070cscc\n" in out, out
    # The installed instance stays; the other world member still updates.
    rows = "\n".join(_rows(run.stdout))
    assert "p1070cscc" not in rows, out
    assert "p1070ctool-2" in rows, out
