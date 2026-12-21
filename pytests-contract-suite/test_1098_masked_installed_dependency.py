"""Backlog #1098: an installed package that `package.mask` hides is reported
under `!!! The following installed packages are masked:` when it is reached
only as a dependency of the walked graph.

`p1098tool-2` is an update of the installed `p1098tool-1` and needs `p1098app`.
`p1098app-1` is installed and needs `p1098lib`; the installed `p1098lib-1` is
listed in `package.mask`. Portage walks the installed `p1098app` and `p1098lib`
as graph nodes, finds `p1098lib-1` masked and prints the block after the
summary (`depgraph.py`, `_validate_blockers`, `_masked_installed`). Charter
property 5: the message names a package the user should upgrade.
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario

LIB = f"{CATEGORY}/p1098lib"
APP = f"{CATEGORY}/p1098app"


def _plan(tmp_path, emerge_binary, args, tree_has_installed_lib=True, autounmask=False):
    env = _scenario(tmp_path, 1)
    repo, root = tmp_path / "repo", tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    if tree_has_installed_lib:
        _ebuild(repo, "p1098lib", "1", "0")
    else:
        # The stage3 case: the installed version is gone from the tree, a
        # newer one is there, and the mask is a range that still hides it.
        _ebuild(repo, "p1098lib", "3", "0")
    _ebuild(repo, "p1098app", "1", "0", LIB)
    _ebuild(repo, "p1098tool", "1", "0")
    _ebuild(repo, "p1098tool", "2", "0", APP + (f" {CATEGORY}/p1098new[x]" if autounmask else ""))
    if autounmask:
        _ebuild(repo, "p1098new", "1", "0", iuse="x")
    write_repo_categories(repo)
    _installed(root, "p1098lib", "1", "0")
    _installed(root, "p1098app", "1", "0", LIB)
    _installed(root, "p1098tool", "1", "0")
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1098tool\n")
    (tmp_path / "cfg/etc/portage/package.mask").write_text(f"={LIB}-1\n" if tree_has_installed_lib else f"<{LIB}-3\n")
    return subprocess.run(
        [str(emerge_binary), "--ignore-default-opts", "--pretend", "--verbose", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.mark.parametrize("tree_has_installed_lib", [True, False])
def test_masked_installed_dependency_is_reported(
    emerge_binary, tmp_path, tree_has_installed_lib
):
    run = _plan(
        tmp_path, emerge_binary, ["--update", "@world"], tree_has_installed_lib
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert len(rows) == 1 and "p1098tool-2" in rows[0], out
    assert "!!! The following installed packages are masked:" in out, out
    assert f"- {LIB}-1::t1077 (masked by: package.mask)" in run.stderr, out


def test_masked_installed_dependency_is_reported_after_an_autounmask_prompt(
    emerge_binary, tmp_path
):
    """The block follows the `--autounmask` prompt, which also ends the run."""
    run = _plan(tmp_path, emerge_binary, ["--update", "@world"], autounmask=True)
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert "USE changes are necessary" in out, out
    assert out.index("USE changes are necessary") < out.index("installed packages are masked"), out
    assert f"- {LIB}-1::t1077 (masked by: package.mask)" in run.stderr, out
