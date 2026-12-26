"""Backlog #1306: `ACCEPT_LICENSE` from the environment stacks with make.conf.

Portage's `config.regenerate()` (`lib/portage/package/ebuild/config.py:
2735-2821`, pinned `327efffc9`) walks `mydbs = configlist[:-1] + [backupenv]`
and concatenates each db's raw `ACCEPT_LICENSE` tokens before pruning and
handing them to `LicenseManager`. The calling process environment is the last
db (`backupenv`), so its tokens add to and can negate the file stack instead
of replacing the whole value.

Atlas fixture `g16_lic` (`env ACCEPT_LICENSE`), captured with pinned Portage
`327efffc9` on 2026-12-24: make.conf `ACCEPT_LICENSE="-* MIT"` and process
environment `ACCEPT_LICENSE="OTHER"` leaves the candidate with `LICENSE="MIT"`
visible; portuale replaces make.conf with `OTHER` and masks it.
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
    (repo / "profiles/repo_name").write_text("t1306\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1306\n\n[t1306]\nlocation = {repo}\n"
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


def _emerge(emerge_binary, env, atoms, solver=()):
    return subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, *atoms],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_env_license_stacks_with_make_conf(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-* MIT"\n')
    env["ACCEPT_LICENSE"] = "OTHER"
    result = _emerge(emerge_binary, env, ["dev-libs/a"], solver=solver)
    assert result.returncode == 0, result.stdout + result.stderr
    assert any(
        line.startswith("[ebuild") and "dev-libs/a-1" in line
        for line in result.stdout.splitlines()
    ), result.stdout
    assert "masked by:" not in result.stdout + result.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_env_license_alone_and_negation_still_apply(emerge_binary, tree, solver):
    """Opposite: without make.conf the env value is the stack (`OTHER` does
    not accept MIT), and an explicit `-*` in the env clears earlier tokens."""
    _, cfg, _, env = tree
    env["ACCEPT_LICENSE"] = "OTHER"
    result = _emerge(emerge_binary, env, ["dev-libs/a"], solver=solver)
    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "MIT" in combined and "masked by:" in combined, combined

    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-* MIT"\n')
    env["ACCEPT_LICENSE"] = "-*"
    result = _emerge(emerge_binary, env, ["dev-libs/a"], solver=solver)
    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "MIT" in combined and "masked by:" in combined, combined
