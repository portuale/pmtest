"""Backlog #1307: `ACCEPT_LICENSE` in a `package.env` file applies to that package.

`make.conf(5)` gives `package.env` env files the format of `make.conf` applied
per package at the `pkg` `USE_ORDER` tier. Portage's `config.setcpv()`
(`lib/portage/package/ebuild/config.py:2088-2102`, pinned `327efffc9`) reads
the matched env files into `configdict["pkg"]`, and `regenerate()` stacks that
tier's `ACCEPT_LICENSE` tokens into the shared `LicenseManager` before checking
`LICENSE` (`_getMissingLicenses`). So make.conf `ACCEPT_LICENSE="-*"` plus
`package.env` env file `ACCEPT_LICENSE="-* MIT"` accepts MIT for that package.

Atlas fixture `g16_lic` (`package.env ACCEPT_LICENSE`), captured with pinned
Portage `327efffc9` on 2026-12-24: Portage plans `dev-libs/a-1`; portuale
ignores the `package.env` value for resolution and masks it.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, package, version, license_name):
    name = f"{package}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\n'
        f'LICENSE="{license_name}"\nKEYWORDS="amd64"\n'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nLICENSE={license_name}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1307\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1307\n\n[t1307]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a", "1", "MIT")

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES",
        "ACCEPT_LICENSE", "USE", "CFLAGS", "FEATURES",
    ):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return repo, cfg, root, env


def _emerge(emerge_binary, env, solver=()):
    return subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "dev-libs/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_package_env_accept_license_applies_to_that_package(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-*"\n')
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('ACCEPT_LICENSE="-* MIT"\n')
    (cfg / "etc/portage/package.env").write_text("dev-libs/a e\n")
    result = _emerge(emerge_binary, env, solver)
    assert result.returncode == 0, result.stdout + result.stderr
    assert any(
        line.startswith("[ebuild") and "dev-libs/a-1" in line
        for line in result.stdout.splitlines()
    ), result.stdout
    assert "masked by:" not in result.stdout + result.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_package_env_for_another_atom_and_control_leave_the_license_masked(
    emerge_binary, tree, solver
):
    """Opposite: a `package.env` line for a different atom does not accept
    this package's MIT license under make.conf `-*`."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-*"\n')
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('ACCEPT_LICENSE="-* MIT"\n')
    (cfg / "etc/portage/package.env").write_text("dev-libs/other e\n")
    result = _emerge(emerge_binary, env, solver)
    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "MIT" in combined and "masked by:" in combined, combined


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_the_calling_environment_wins_over_package_env(emerge_binary, tree, solver):
    """make.conf(5): the environment is stronger than every file."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('ACCEPT_LICENSE="MIT"\n')
    (cfg / "etc/portage/package.env").write_text("dev-libs/a e\n")
    assert _emerge(emerge_binary, env, solver).returncode == 0
    refused = _emerge(emerge_binary, dict(env, ACCEPT_LICENSE="-MIT"), solver)
    out = refused.stdout + refused.stderr
    assert refused.returncode != 0 and "MIT" in out, out
