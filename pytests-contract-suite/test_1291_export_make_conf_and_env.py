"""Backlog #1291: `export VAR=...` lines in `make.conf` and package env files.

Portage `getconfig` skips a standalone `export` token before reading the
variable name (`lib/portage/util/__init__.py:835-837`, pinned Portage
`327efffc9`). Captured with pinned Portage `327efffc9` on this tree shape
(2026-12-26):

- `make.conf` with `export ACCEPT_KEYWORDS="~amd64"` and `export CFLAGS="-O3"`:
  `emerge -p app-misc/a` (`KEYWORDS="~amd64"`) exits 0 and plans
  `app-misc/a-1`; `emerge --info` prints `CFLAGS="-O3"` and
  `ACCEPT_KEYWORDS="amd64 ~amd64"`.
- `package.env` env file containing `export USE="foo"` for `app-misc/b`
  (`IUSE="foo bar"`): `emerge -pv app-misc/b` exits 0 and plans
  `app-misc/b-1` with `USE="foo ..."` (`g16_penv` row `env file control`).

The charter's property 5 and "healthy installation" goal also favour reading
the file the user wrote over silently dropping assignments. Portage is cited
for the concrete `export` grammar; the control tests pin that plain `KEY=...`
assignments behave the same way.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, keywords, iuse=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="test {package}"\nSLOT="0"\n'
        f'IUSE="{iuse}"\nKEYWORDS="{keywords}"\n'
    )
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=test {package}\nEAPI=8\nIUSE={iuse}\n"
        f"KEYWORDS={keywords}\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1291\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "profiles/info_vars").write_text("CFLAGS\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1291\n\n[t1291]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1", "~amd64", iuse="foo bar")
    _ebuild(repo, "b-1", "amd64", iuse="foo bar")

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "ACCEPT_KEYWORDS", "CFLAGS", "EROOT", "PORTDIR",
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


def _emerge(emerge_binary, env, *args):
    return subprocess.run(
        [emerge_binary, "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_export_in_make_conf_applies(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text(
        'export ACCEPT_KEYWORDS="~amd64"\nexport CFLAGS="-O3"\n'
    )
    result = _emerge(emerge_binary, env, "-p", *solver, "app-misc/a")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout and "[ebuild" in result.stdout, result.stdout
    assert "masked" not in result.stdout, result.stdout

    info = _emerge(emerge_binary, env, "--info")
    assert info.returncode == 0, info.stdout + info.stderr
    assert 'CFLAGS="-O3"' in info.stdout, info.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_export_in_package_env_file_applies(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('export USE="foo"\n')
    (cfg / "etc/portage/package.env").write_text("app-misc/b e\n")
    result = _emerge(emerge_binary, env, "-pv", *solver, "app-misc/b")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[ebuild" in result.stdout and "app-misc/b-1" in result.stdout, result.stdout
    assert 'USE="foo' in result.stdout, result.stdout


def test_plain_assignments_and_export_named_vars_are_untouched(emerge_binary, tree):
    """Opposite case: non-`export` lines still apply, and a variable whose
    name merely starts with `export` (`exportFOO`) is not split at `export`."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text(
        'ACCEPT_KEYWORDS="~amd64"\nCFLAGS="-O2"\nexportFOO="keep"\n'
    )
    result = _emerge(emerge_binary, env, "-p", "app-misc/a")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    info = _emerge(emerge_binary, env, "--info")
    assert 'CFLAGS="-O2"' in info.stdout, info.stdout
