"""Backlog #1260: `--changed-slot` does not take a binary with the old SLOT.

Expected behaviour, from Portage 3.0.84 `_wrapped_select_pkg_highest_available_imp`
(`lib/_emerge/depgraph.py`, the `changed_slot` arm calling `_changed_slot(pkg)`
which compares the package's own SLOT with the current ebuild at that version)
and the atlas fixture `g5_changedslot`: the ebuild of `dev-libs/a-1` declares
SLOT=2 while the binary of the same version records SLOT=1. With
`--usepkg --changed-slot` Portage skips the binary (continuing to look for a
binary with the desired SLOT) and plans ebuild a-1:2; without the flag the
binary is planned (the control).
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version, slot):
    pf = f"{name}-{version}"
    text = f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _packages_index(pkgdir, entry):
    pkgdir.mkdir(parents=True)
    cpv, slot = entry
    name_version = cpv.split("/", 1)[1]
    name = name_version.rsplit("-", 1)[0]
    version = name_version.rsplit("-", 1)[1]
    fields = {
        "IUSE": "",
        "KEYWORDS": "amd64",
        "USE": "",
        "SLOT": slot,
        "REPO": "t1260",
        "CHOST": "",
        "DEPEND": "",
        "RDEPEND": "",
        "BDEPEND": "",
        "IDEPEND": "",
        "PDEPEND": "",
        "BUILD_ID": "",
        "BUILD_TIME": "0",
        "LICENSE": "",
        "PROPERTIES": "",
        "RESTRICT": "",
        "repository": "t1260",
    }
    lines = [
        f"CPV: {cpv}",
        "DEFINED_PHASES: -",
        f"DESCRIPTION: {name}-{version}",
        "EAPI: 8",
    ] + [f"{key}: {value}" for key, value in fields.items()]
    (pkgdir / "Packages").write_text(
        "VERSION: 0\nTIMESTAMP: 0\nPACKAGES: 1\n\n" + "\n".join(lines) + "\n"
    )


def _installed(root, name, version, slot):
    entry = root / "var/db/pkg" / CATEGORY / f"{name}-{version}"
    entry.mkdir(parents=True)
    fields = {
        "CATEGORY": CATEGORY,
        "PF": f"{name}-{version}",
        "SLOT": slot,
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "IUSE": "",
        "USE": "",
        "DEPEND": "",
        "RDEPEND": "",
        "repository": "t1260",
        "BUILD_TIME": "0",
        "COUNTER": "1",
        "DESCRIPTION": f"{name}-{version}",
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _scenario(tmp_path, *, installed=False):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1260\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1260\n\n[t1260]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _ebuild(repo, "a", "1", "2")
    write_repo_categories(repo)
    _packages_index(pkgdir, ("dev-libs/a-1", "1"))
    if installed:
        _installed(root, "a", "1", "1")
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "GENTOO_MIRRORS"):
        env.pop(key, None)
    return env


def _run(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr, [
        line for line in run.stdout.splitlines() if line.startswith("[")
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_changed_slot_skips_a_binary_with_the_old_slot(
    emerge_binary, tmp_path, solver
):
    env = _scenario(tmp_path)
    rc, out, rows = _run(
        emerge_binary, env, "--usepkg", "--changed-slot", *solver, "dev-libs/a"
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild") and "dev-libs/a-1" in rows[0], out
    assert "[binary" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_changed_slot_reinstalls_the_installed_old_slot_from_the_ebuild(
    emerge_binary, tmp_path, solver
):
    env = _scenario(tmp_path, installed=True)
    rc, out, rows = _run(
        emerge_binary,
        env,
        "--usepkg",
        "--changed-slot",
        "--update",
        *solver,
        "dev-libs/a",
    )
    assert rc == 0, out
    assert rows and all(r.startswith("[ebuild") for r in rows), out
    assert any("dev-libs/a-1" in r for r in rows), out
    assert "[binary" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_without_changed_slot_the_binary_is_still_planned(
    emerge_binary, tmp_path, solver
):
    """Opposite: the control run takes the binary with SLOT=1."""
    env = _scenario(tmp_path)
    rc, out, rows = _run(emerge_binary, env, "--usepkg", *solver, "dev-libs/a")
    assert rc == 0, out
    assert len(rows) == 1 and rows[0].startswith("[binary") and "dev-libs/a-1:1" in rows[0], out
