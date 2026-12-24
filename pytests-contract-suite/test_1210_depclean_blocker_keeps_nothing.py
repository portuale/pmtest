"""Backlog #1210: a blocker does not keep the package it names installed.

Shape from `emerge -pc` on the portuale container (2026-12-24):
`dev-build/autoconf-archive` records `!>=gnome-base/gnome-common-3.14.0-r1`
in `RDEPEND`, and portuale counted it as a reason to keep `gnome-common`.
Portage 3.0.84 lists it to remove.

PMS (block operator): a blocker says the package must not be installed
beside this one. It is no dependency.
"""

import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario


@pytest.mark.parametrize("blocker", ["!", "!!"])
def test_a_blocked_package_is_not_kept_by_the_blocker(
    emerge_binary, tmp_path, blocker
):
    import shutil

    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    atom = f"{blocker}<{CATEGORY}/p1210old-2"
    _ebuild(repo, "p1210app", "1", "0", atom)
    _ebuild(repo, "p1210old", "1", "0")
    write_repo_categories(repo)
    _installed(root, "p1210app", "1", "0", atom)
    _installed(root, "p1210old", "1", "0")
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1210app\n")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean", f"{CATEGORY}/p1210old"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert f"All selected packages: ={CATEGORY}/p1210old-1" in run.stdout, out


def test_a_blocked_old_version_is_not_kept_by_the_blocker(emerge_binary, tmp_path):
    """`--prune` has its own walk: the blocked older version goes too."""
    import shutil

    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    atom = f"!<{CATEGORY}/p1210old-2"
    _ebuild(repo, "p1210app", "1", "0", atom)
    _ebuild(repo, "p1210old", "2", "0")
    write_repo_categories(repo)
    _installed(root, "p1210app", "1", "0", atom)
    _installed(root, "p1210old", "1", "0")
    _installed(root, "p1210old", "2", "0")
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1210app\n")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--prune", f"{CATEGORY}/p1210old"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert f"All selected packages: ={CATEGORY}/p1210old-1" in run.stdout, out
