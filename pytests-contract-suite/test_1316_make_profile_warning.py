"""Backlog #1316: a missing or non-symlink `make.profile` is reported.

Portage `Settings.validate()` (`lib/portage/package/ebuild/config.py:1438-1485`)
marks the profile broken when there is no profile path, no `ARCH`, or the
profile directory has none of `make.defaults`, `parent`, `packages`,
`use.force`, `use.mask`, and prints:

    !!! <abs path> is not a symlink and will probably prevent most merges.
    !!! It should point into a profile within <PORTDIR>/profiles/
    !!! (You can safely ignore this message when syncing. It's harmless.)

Pinned Portage `327efffc9` on the atlas `g16_validate` shape (`no profile
link`, 2026-12-24) prints this block through `emerge --pretend`.

Expected value: Portage's three lines on stderr, pointing at
`etc/portage/make.profile`; a valid symlink to a real profile stays silent.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name):
    package, version = name.rsplit("-", 1)
    text = f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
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
    (repo / "profiles/repo_name").write_text("t1316\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/arch.list").write_text("amd64\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1316\n\n[t1316]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.conf").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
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
    return repo, cfg, env


def _emerge(emerge_binary, env):
    return subprocess.run(
        [emerge_binary, "--pretend", "--color=n", "app-misc/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_missing_make_profile_warns_once(emerge_binary, tree):
    repo, cfg, env = tree
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    profile = cfg / "etc/portage/make.profile"
    assert f"!!! {profile} is not a symlink and will probably prevent most merges." in result.stderr, result.stderr
    assert f"!!! It should point into a profile within {repo}/profiles/" in result.stderr, result.stderr
    assert "!!! (You can safely ignore this message when syncing. It's harmless.)" in result.stderr, result.stderr
    assert result.stderr.count("is not a symlink") == 1, result.stderr


def test_plain_make_profile_directory_without_profile_files_warns_once(emerge_binary, tree):
    _, cfg, env = tree
    profile = cfg / "etc/portage/make.profile"
    profile.mkdir()
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert f"!!! {profile} is not a symlink" in result.stderr, result.stderr
    assert result.stderr.count("is not a symlink") == 1, result.stderr


def test_valid_make_profile_symlink_stays_silent(emerge_binary, tree):
    repo, cfg, env = tree
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "not a symlink" not in result.stderr, result.stderr
