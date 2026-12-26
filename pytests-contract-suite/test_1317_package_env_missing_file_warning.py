"""Backlog #1317: a `package.env` line naming a missing file is reported.

Portage `_grab_pkg_env` (`lib/portage/package/ebuild/config.py:2392-2398`)
writes on stderr:

    !!! <configroot>/etc/portage/package.env references non-existent file: <configroot>/etc/portage/env/<name>

and continues with exit code 0. Pinned Portage `327efffc9` on the atlas
`g16_penv` shape (`package.env` line `dev-libs/a nope`, 2026-12-24) prints
that line while planning the package.

Expected value: Portage's message on stderr, once; an existing env file
stays silent.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\nIUSE="foo"\n'
    )
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"IUSE=foo\nKEYWORDS=amd64\nSLOT=0\n"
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
    (repo / "profiles/repo_name").write_text("t1317\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/arch.list").write_text("amd64\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1317\n\n[t1317]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1")

    env = dict(os.environ)
    for key in ("ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES"):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return cfg, env


def _emerge(emerge_binary, env):
    return subprocess.run(
        [emerge_binary, "--pretend", "--verbose", "--color=n", "app-misc/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_missing_package_env_file_warns_once(emerge_binary, tree):
    cfg, env = tree
    (cfg / "etc/portage/package.env").write_text("app-misc/a nope\n")
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    expected = (
        f"!!! {cfg}/etc/portage/package.env references non-existent file: "
        f"{cfg}/etc/portage/env/nope"
    )
    assert expected in result.stderr, result.stderr
    assert result.stderr.count("references non-existent file") == 1, result.stderr


def test_existing_package_env_file_stays_silent(emerge_binary, tree):
    cfg, env = tree
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('USE="foo"\n')
    (cfg / "etc/portage/package.env").write_text("app-misc/a e\n")
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert 'USE="foo"' in result.stdout, result.stdout
    assert "references non-existent file" not in result.stderr, result.stderr
