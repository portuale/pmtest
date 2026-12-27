"""Backlog #1272: `--depclean` matches an installed package by its ebuild slot.

`dev-libs/b` (world) has `RDEPEND="dev-libs/a:1"`. `dev-libs/a-1` is installed
with recorded `SLOT=0`, while its ebuild in the tree says `SLOT=1`.
Expected from Portage 3.0.84 on the atlas fixture `g10_slotfb_depclean`
(2026-12-24) and Portage's remove-mode selection (`depgraph.py`,
`_iter_match_pkgs_atom`: when the recorded slot matches no installed package,
the ebuild at the same cpv supplies the slot for a slot atom): `dev-libs/a-1`
is kept, only `dev-libs/c-1` is selected for removal, and depclean exits 0.

Temporary roots and a generated repository. The oracle is the exit status and
the `--depclean` selection line.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cpv, rdepend="", slot="0"):
    category, package_version = cpv.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="{slot}"\n'
        f'KEYWORDS="amd64"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package_version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / package_version).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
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
        ("repository", "t1272"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1272\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1272\n\n[t1272]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("dev-libs/b\n")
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
def test_an_installed_slot_that_matches_the_ebuild_keeps_the_package(
    emerge_binary, tmp_path, solver
):
    repo, root, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/a-1", slot="1")
    _ebuild(repo, "dev-libs/b-1", "dev-libs/a:1")
    _ebuild(repo, "dev-libs/c-1")
    write_repo_categories(repo)
    _installed(root, "dev-libs/a-1", slot="0")
    _installed(root, "dev-libs/b-1", "dev-libs/a:1")
    _installed(root, "dev-libs/c-1")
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
    assert "All selected packages: =dev-libs/c-1" in run.stdout, out
    assert "not being installed" not in out, out
    assert "=dev-libs/a-1" not in run.stdout, out


def test_matching_recorded_slot_keeps_the_same_result(emerge_binary, tmp_path):
    repo, root, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/a-1", slot="1")
    _ebuild(repo, "dev-libs/b-1", "dev-libs/a:1")
    _ebuild(repo, "dev-libs/c-1")
    write_repo_categories(repo)
    _installed(root, "dev-libs/a-1", slot="1")
    _installed(root, "dev-libs/b-1", "dev-libs/a:1")
    _installed(root, "dev-libs/c-1")
    run = _depclean(emerge_binary, env)
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =dev-libs/c-1" in run.stdout, out


def test_a_slot_missing_from_the_ebuild_still_stops_depclean(
    emerge_binary, tmp_path
):
    repo, root, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/a-1", slot="1")
    _ebuild(repo, "dev-libs/b-1", "dev-libs/a:2")
    _ebuild(repo, "dev-libs/c-1")
    write_repo_categories(repo)
    _installed(root, "dev-libs/a-1", slot="0")
    _installed(root, "dev-libs/b-1", "dev-libs/a:2")
    _installed(root, "dev-libs/c-1")
    run = _depclean(emerge_binary, env)
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert "dev-libs/a:2 pulled in by:" in out, out
    assert "dev-libs/b-1" in out, out
    assert "All selected packages" not in run.stdout, out
