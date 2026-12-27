"""Backlog #1248: a bare name selects packages present only as binary or installed.

Expected from Portage 3.0.84 on atlas fixture `g8_args` (2026-12-24):
`emerge --usepkg bin` finds the binary-only `dev-libs/bin`, and
`emerge --update orphan` finds the installed-only `dev-libs/orphan` and
plans nothing. Without `--usepkg` the binary database is not consulted, so
the binary-only bare name stays a missing-package error.

Temporary roots, a generated repository and a copied fixture binary package.
"""

import hashlib
import os
import shutil
import subprocess

import pytest

from conftest import FIXTURES_ROOT, write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version):
    pf = f"{name}-{version}"
    text = f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, version):
    pf = f"{name}-{version}"
    vdb = root / "var/db/pkg" / CATEGORY / pf
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", CATEGORY),
        ("PF", pf),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("repository", "t1248"),
    ):
        (vdb / key).write_text(value + "\n")


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        pkgdir / CATEGORY,
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1248\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1248\n\n[t1248]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _ebuild(repo, "a", "1")
    shutil.copy(
        FIXTURES_ROOT / "pkgdir" / CATEGORY / "binaryonlypkg-1.0.tbz2",
        pkgdir / CATEGORY / "binaryonlypkg-1.0.tbz2",
    )
    _installed(root, "orphan", "1")
    write_repo_categories(repo)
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
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES"):
        env.pop(key, None)
    return env


def _run(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_bare_binary_only_name_is_found_with_usepkg(emerge_binary, tmp_path, solver):
    """With --usepkg the bare name resolves to the binary-only package."""
    env = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, "--usepkg", "binaryonlypkg")
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[")]
    assert any(
        "dev-libs/binaryonlypkg-1.0" in line and "[binary" in line for line in rows
    ), out


def test_bare_installed_only_name_is_found(emerge_binary, tmp_path):
    """The bare name of an ebuild-less installed package resolves.

    Checked with the default solver: pubgrub refuses the same qualified
    target (``dev-libs/orphan --update``) on its own, an existing solver
    limitation outside this argument-expansion fix.
    """
    env = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, "--update", "orphan")
    assert rc == 0, out
    assert "no ebuilds to satisfy" not in out, out
    assert "Total: 0 packages" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_bare_binary_only_name_without_usepkg_stays_missing(emerge_binary, tmp_path, solver):
    """Control: the binary database is only consulted with --usepkg."""
    env = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, "binaryonlypkg")
    assert rc == 1, out
    assert 'there are no ebuilds to satisfy "binaryonlypkg"' in out, out


def test_unknown_bare_name_is_still_a_missing_error(emerge_binary, tmp_path):
    """Control: an unknown bare name remains a resolution error."""
    env = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, "nosuchpackage")
    assert rc == 1, out
    assert 'there are no ebuilds to satisfy "nosuchpackage"' in out, out
