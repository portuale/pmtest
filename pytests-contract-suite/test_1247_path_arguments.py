"""Backlog #1247: emerge accepts a binary-package path and an ebuild path.

Expected from Portage 3.0.84 on atlas fixture `g8_args` (2026-12-24): the
binary package path plans its binary row without `--usepkg`, and the ebuild
path plans that ebuild. A plain atom still resolves, and a path that is not
an ebuild in any configured repository keeps Portage's error.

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
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    return pkg_dir / f"{pf}.ebuild"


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
    (repo / "profiles/repo_name").write_text("t1247\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1247\n\n[t1247]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    ebuild = _ebuild(repo, "a", "1")
    write_repo_categories(repo)
    binpkg = pkgdir / CATEGORY / "binaryonlypkg-1.0.tbz2"
    shutil.copy(
        FIXTURES_ROOT / "pkgdir" / CATEGORY / "binaryonlypkg-1.0.tbz2",
        binpkg,
    )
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
    return env, ebuild, binpkg


def _run(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--color=n", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_binary_package_path_is_planned_without_usepkg(emerge_binary, tmp_path, solver):
    """The path names a real binpkg in PKGDIR; it must merge as its binary."""
    env, _ebuild_path, binpkg = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, str(binpkg))
    assert rc == 0, out
    assert "invalid atom" not in out, out
    rows = [line for line in out.splitlines() if line.startswith("[")]
    assert any(
        "dev-libs/binaryonlypkg-1.0" in line and "[binary" in line for line in rows
    ), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_ebuild_path_is_planned(emerge_binary, tmp_path, solver):
    """The ebuild file path resolves to the ebuild it names."""
    env, ebuild_path, _binpkg = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, str(ebuild_path))
    assert rc == 0, out
    assert "invalid atom" not in out, out
    rows = [line for line in out.splitlines() if line.startswith("[")]
    assert any("dev-libs/a-1" in line and "[ebuild" in line for line in rows), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_plain_atom_still_resolves(emerge_binary, tmp_path, solver):
    """Control: an ordinary atom target is unchanged by path handling."""
    env, _ebuild_path, _binpkg = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, "dev-libs/a")
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[")]
    assert any("dev-libs/a-1" in line and "[ebuild" in line for line in rows), out


def test_ebuild_outside_any_repo_is_rejected(emerge_binary, tmp_path):
    """Control: a stray ebuild path is not silently accepted."""
    env, _ebuild_path, _binpkg = _setup(tmp_path)
    stray = tmp_path / "elsewhere" / "dev-libs" / "ghost" / "ghost-1.ebuild"
    stray.parent.mkdir(parents=True)
    stray.write_text('EAPI=8\nDESCRIPTION="ghost"\nSLOT="0"\n')
    rc, out = _run(emerge_binary, env, str(stray))
    assert rc != 0, out
    assert "not in a valid ebuild repository hierarchy" in out, out
