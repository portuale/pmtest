"""Backlog #1290 (owner decision D3, 2026-12-25): a profile `package.mask`
`-atom` removes the repository's mask.

PMS does not require a `-spec` to remove a global (repository) mask, so both
readings are allowed; the charter leaves what the documents do not decide to
the owner. Decision D3 (2026-12-25) keeps portuale's reading: the profile
`-atom` cancels the repository's `profiles/package.mask` entry and the package
is merged. Atlas scenario `g16_formats2` run 9 (`repo package.mask removal
-atom`, #1290 present against pinned Portage 327efffc9): portuale plans
`dev-libs/a-1`; Portage keeps it masked and warns about the unmatched removal.

Opposite cases: without a profile removal line the repository mask still masks
the package (`masked by: package.mask`), and a profile `-atom` removes only its
own atom, leaving another repository-masked package masked.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name):
    package, _ = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="test {package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=test {package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1290\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1290\n\n[t1290]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1")
    _ebuild(repo, "b-1")
    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "ACCEPT_KEYWORDS", "EROOT", "PORTDIR",
    ):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return repo, cfg, env


def _emerge(emerge_binary, env, *args):
    return subprocess.run(
        [emerge_binary, "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _plan_rows(stdout):
    return [ln for ln in stdout.splitlines() if ln.startswith("[ebuild")]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_profile_removal_atom_removes_the_repository_mask(
    emerge_binary, tree, solver
):
    repo, _, env = tree
    (repo / "profiles/package.mask").write_text("dev-libs/a\n")
    (repo / "profiles/default/package.mask").write_text("-dev-libs/a\n")
    result = _emerge(emerge_binary, env, "-pv", *solver, "dev-libs/a")
    assert result.returncode == 0, result.stdout + result.stderr
    rows = _plan_rows(result.stdout)
    assert len(rows) == 1 and "dev-libs/a-1" in rows[0], result.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_repository_mask_alone_still_masks_the_package(
    emerge_binary, tree, solver
):
    """Opposite: without a profile removal line the repository mask still applies."""
    repo, _, env = tree
    (repo / "profiles/package.mask").write_text("dev-libs/a\n")
    result = _emerge(emerge_binary, env, "-p", *solver, "dev-libs/a")
    combined = result.stdout + result.stderr
    assert "masked by: package.mask" in combined, combined
    assert not _plan_rows(result.stdout), result.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_profile_removal_atom_removes_only_its_atom(emerge_binary, tree, solver):
    repo, _, env = tree
    (repo / "profiles/package.mask").write_text("dev-libs/a\ndev-libs/b\n")
    (repo / "profiles/default/package.mask").write_text("-dev-libs/a\n")
    a = _emerge(emerge_binary, env, "-pv", *solver, "dev-libs/a")
    assert a.returncode == 0, a.stdout + a.stderr
    assert "dev-libs/a-1" in a.stdout, a.stdout
    b = _emerge(emerge_binary, env, "-p", *solver, "dev-libs/b")
    combined = b.stdout + b.stderr
    assert "masked by: package.mask" in combined, combined
    assert not _plan_rows(b.stdout), b.stdout
