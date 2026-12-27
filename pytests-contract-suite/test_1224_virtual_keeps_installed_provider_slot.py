"""Backlog #1224: a slotted virtual prefers the slot whose provider is installed.

Expected from Portage 3.0.84 on atlas fixture `g2_virt` (2026-12-24): with
`dev-java/gcj-1.4` installed and no `-u`, app's plain `virtual/jdk` dependency
must select `virtual/jdk-1.4` (its provider is installed), not the higher
`virtual/jdk-1.5` slot and its uninstalled provider `dev-java/sun`.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, slot="0", rdepend=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="{slot}"\n'
        f'KEYWORDS="amd64"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cp, slot="0", rdepend=""):
    category, package_version = cp.split("/")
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
        ("repository", "t1224"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1224\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1224\n\n[t1224]\nlocation = {repo}\n"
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


def _virtuals(repo, *, flat=False):
    _ebuild(repo, "app-misc/app-1", rdepend="virtual/jdk")
    if flat:
        d14 = "dev-java/gcj:1.4"
        d15 = "dev-java/sun:1.5"
    else:
        d14 = "|| ( dev-java/gcj:1.4 )"
        d15 = "|| ( dev-java/sun:1.5 )"
    _ebuild(repo, "virtual/jdk-1.4", slot="1.4", rdepend=d14)
    _ebuild(repo, "virtual/jdk-1.5", slot="1.5", rdepend=d15)
    _ebuild(repo, "dev-java/gcj-1.4", slot="1.4")
    _ebuild(repo, "dev-java/sun-1.5", slot="1.5")


def _rows(stdout):
    return "".join(line for line in stdout.splitlines() if line.startswith("["))


def _run(emerge_binary, env, args):
    return subprocess.run(
        [str(emerge_binary), "--pretend", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub selects plain virtual packages without dependency ranking in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
@pytest.mark.parametrize("flat", [False, True], ids=["or-virtual", "flat-virtual"])
def test_installed_provider_slot_wins(emerge_binary, tmp_path, solver, flat):
    repo, root, env = _scenario(tmp_path)
    _virtuals(repo, flat=flat)
    _installed(root, "dev-java/gcj-1.4", slot="1.4")
    write_repo_categories(repo)
    run = _run(emerge_binary, env, [*solver, "app-misc/app"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "virtual/jdk-1.4" in rows, out
    assert "app-misc/app-1" in rows, out
    assert "virtual/jdk-1.5" not in rows, out
    assert "dev-java/sun-1.5" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_without_any_installed_provider_the_highest_slot_is_taken(
    emerge_binary, tmp_path, solver
):
    repo, _root, env = _scenario(tmp_path)
    _virtuals(repo)
    write_repo_categories(repo)
    run = _run(emerge_binary, env, [*solver, "app-misc/app"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "virtual/jdk-1.5" in rows, out
    assert "dev-java/sun-1.5" in rows, out
    assert "virtual/jdk-1.4" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_update_still_upgrades_to_the_higher_slot(emerge_binary, tmp_path, solver):
    repo, root, env = _scenario(tmp_path)
    _virtuals(repo)
    _installed(root, "dev-java/gcj-1.4", slot="1.4")
    write_repo_categories(repo)
    run = _run(emerge_binary, env, [*solver, "--update", "--deep", "app-misc/app"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "virtual/jdk-1.5" in rows, out
    assert "dev-java/sun-1.5" in rows, out
    assert "virtual/jdk-1.4" not in rows, out
