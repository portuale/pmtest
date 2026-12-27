"""Backlog #1287: a `virtual/` arm is ranked by its dependency, not counted as installed.

A `|| ( virtual/v app/a )` group with `app/a` installed pulled `app/b` and
`virtual/v` because the virtual arm was not expanded to its dependency and the
`virtual/` category made it count as installed. Expected from Portage
327efffc9 on the atlas fixture `g15_orbatch` (`virtinst`, `virtbroken`,
2026-12-24): the installed arm wins, and a broken virtual arm loses to an
available one.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend=""):
    category, package = cp.split("/")
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-1"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-1\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cpv, rdepend=""):
    category, package_version = cpv.split("/")
    package, version = package_version.rsplit("-", 1)
    vdb = root / "var/db/pkg" / category / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", f"{package}-{version}"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("RDEPEND", rdepend),
        ("repository", "t1287"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1287\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1287\n\n[t1287]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, root, env


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_installed_arm_wins_over_an_uninstalled_virtual_arm(emerge_binary, tmp_path, solver):
    repo, root, env = _scenario(tmp_path)
    for name in "abcd":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "virtual/v", "app/b")
    _ebuild(repo, "app/p", "|| ( virtual/v app/a )")
    _installed(root, "app/a-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/p-1" in rows, out
    assert "app/a-1" not in rows, out
    assert "app/b-1" not in rows, out
    assert "virtual/v-1" not in rows, out


def test_broken_virtual_arm_loses_to_an_available_arm(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path)
    for name in "abcd":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "virtual/v", "app/missing")
    _ebuild(repo, "app/p", "|| ( virtual/v app/a )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/a-1" in rows and "app/p-1" in rows, out
    assert "virtual/v-1" not in rows, out
