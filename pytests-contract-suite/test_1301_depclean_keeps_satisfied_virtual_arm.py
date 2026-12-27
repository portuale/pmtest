"""Backlog #1301: `--depclean` keeps the satisfied arm of a `||` group.

`app/p` (world) has `RDEPEND="|| ( virtual/v app/a )"`. Both `virtual/v` and
`app/a` are installed; `virtual/v` needs `app/b`, which is not installed.
Expected from Portage 327efffc9 on the atlas fixture `g15_depclean`
(2026-12-24) and from PMS dependency semantics: the `||` group is satisfied by
the `app/a` arm (Portage `depgraph.py`, `_dep_check_composite_db._visible` ->
`_virt_deps_visible` drops the virtual whose RDEPEND is unmet), so `virtual/v`
is unreachable and the cleanlist holds only it.
Charter property 1: every kept package has its runtime dependencies met.

Temporary roots and a generated repository. The oracle is the exit status and
the `--depclean` selection line.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend="", slot="0"):
    category, package = cp.split("/")
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-1"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-1\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cpv, rdepend="", slot="0"):
    category, package_version = cpv.split("/")
    package, version = package_version.rsplit("-", 1)
    vdb = root / "var/db/pkg" / category / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", f"{package}-{version}"),
        ("SLOT", slot),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("RDEPEND", rdepend),
        ("repository", "t1301"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1301\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1301\n\n[t1301]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("app/p\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, root, env


def _depclean(emerge_binary, env):
    return subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_virtual_arm_with_a_missing_dep_gives_way_to_the_satisfied_arm(
    emerge_binary, tmp_path, solver
):
    repo, root, env = _scenario(tmp_path)
    dep = "|| ( virtual/v app/a )"
    for name in "abd":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", dep)
    _ebuild(repo, "virtual/v", "app/b")
    write_repo_categories(repo)
    _installed(root, "app/a-1")
    _installed(root, "app/p-1", dep)
    _installed(root, "virtual/v-1", "app/b")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "--depclean"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =virtual/v-1" in run.stdout, out
    assert "not being installed" not in out, out
    assert "=app/a-1" not in run.stdout, out


def test_the_second_arm_satisfied_still_selects_that_arm(emerge_binary, tmp_path):
    repo, root, env = _scenario(tmp_path)
    dep = "|| ( app/a virtual/v )"
    for name in "abd":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", dep)
    _ebuild(repo, "virtual/v", "app/b")
    write_repo_categories(repo)
    _installed(root, "app/a-1")
    _installed(root, "app/p-1", dep)
    _installed(root, "virtual/v-1", "app/b")
    run = _depclean(emerge_binary, env)
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =virtual/v-1" in run.stdout, out


def test_a_broken_direct_virtual_dependency_still_stops_depclean(
    emerge_binary, tmp_path
):
    repo, root, env = _scenario(tmp_path)
    dep = "virtual/v"
    for name in "abd":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", dep)
    _ebuild(repo, "virtual/v", "app/b")
    write_repo_categories(repo)
    _installed(root, "app/a-1")
    _installed(root, "app/p-1", dep)
    _installed(root, "virtual/v-1", "app/b")
    run = _depclean(emerge_binary, env)
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert "app/b pulled in by:" in out, out
    assert "virtual/v-1" in out, out
    assert "All selected packages" not in run.stdout, out
