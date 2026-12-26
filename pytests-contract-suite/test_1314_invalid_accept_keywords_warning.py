"""Backlog #1314: an invalid `ACCEPT_KEYWORDS` token is reported.

Portage `Settings.validate()` (`lib/portage/package/ebuild/config.py:1416-1436`)
warns `!!! INVALID ACCEPT_KEYWORDS: <token>` for each token that is not in
`profiles/arch.list` (plain or `~`-prefixed), its `-`-negated form, or the
`*`/`~*`/`**` wildcards. Pinned Portage `327efffc9` on the atlas
`g16_validate` shape (`arch.list` x86/amd64, `ACCEPT_KEYWORDS="x86 amd46
~x68"`, 2026-12-24) prints the warning for `amd46` and `~x68` only.

Expected value: Portage's `!!! INVALID ACCEPT_KEYWORDS:` wording on stderr,
one line per invalid token; a valid set stays silent.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="x86"\n'
    )
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=x86\nSLOT=0\n"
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
    (repo / "profiles/repo_name").write_text("t1314\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/arch.list").write_text("x86\namd64\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="x86"\nACCEPT_KEYWORDS="x86"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1314\n\n[t1314]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1")

    env = dict(os.environ)
    for key in ("ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "ACCEPT_KEYWORDS"):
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
        [emerge_binary, "--pretend", "--color=n", "app-misc/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_invalid_accept_keywords_warn_each_token_once(emerge_binary, tree):
    cfg, env = tree
    (cfg / "etc/portage/make.conf").write_text(
        'ACCEPT_KEYWORDS="x86 amd46 ~x68"\n'
    )
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "!!! INVALID ACCEPT_KEYWORDS: amd46" in result.stderr, result.stderr
    assert "!!! INVALID ACCEPT_KEYWORDS: ~x68" in result.stderr, result.stderr
    assert result.stderr.count("INVALID ACCEPT_KEYWORDS") == 2, result.stderr
    assert "INVALID ACCEPT_KEYWORDS: x86" not in result.stderr, result.stderr


def test_valid_accept_keywords_stay_silent(emerge_binary, tree):
    cfg, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_KEYWORDS="x86 ~amd64"\n')
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "INVALID ACCEPT_KEYWORDS" not in result.stderr, result.stderr
