"""Backlog #1255: `--update-if-installed` still reports a masked target.

Expected from Portage 3.0.84 on atlas fixture `g8_uii` (2026-12-24): a masked
package that is not installed is not silently skipped; the run prints the
masked-package block and exits 1, like the same target without the option.
A visible uninstalled package is still skipped with `Total: 0 packages`.

Temporary roots and a generated repository.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, name, version, keywords="amd64"):
    pf = f"{name}-{version}"
    text = f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="{keywords}"\n'
    pkg_dir = repo / "dev-libs" / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / "dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS={keywords}\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1255\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1255\n\n[t1255]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _ebuild(repo, "masked", "1", keywords="~amd64")
    _ebuild(repo, "visible", "1")
    write_repo_categories(repo)
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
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
def test_update_if_installed_reports_a_masked_target(emerge_binary, tmp_path, solver):
    """The masked uninstalled target is reported, not skipped."""
    env = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, "--update-if-installed", "dev-libs/masked")
    assert rc == 1, out
    assert "All ebuilds that could satisfy" in out, out
    assert "have been masked" in out, out
    assert "masked by: ~amd64 keyword" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_update_if_installed_still_skips_a_visible_uninstalled_target(
    emerge_binary, tmp_path, solver
):
    """Control: a visible candidate with no installed instance is skipped."""
    env = _setup(tmp_path)
    rc, out = _run(emerge_binary, env, *solver, "--update-if-installed", "dev-libs/visible")
    assert rc == 0, out
    assert "Total: 0 packages" in out, out
    assert "masked" not in out, out
