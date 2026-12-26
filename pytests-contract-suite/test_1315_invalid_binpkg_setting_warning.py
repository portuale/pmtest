"""Backlog #1315: an invalid `BINPKG_FORMAT` or `BINPKG_COMPRESS` is reported.

Portage `Settings.validate()` (`lib/portage/package/ebuild/config.py:1558-1576`)
warns `!!! BINPKG_FORMAT contains invalid or unsupported format: <value>`
(only `xpak` and `gpkg` are supported, `portage.const.py:297`) and
`!!! BINPKG_COMPRESS contains invalid or unsupported compression method:
<value>` (the seven `_compressors` in
`lib/portage/util/compression_probe.py`). Pinned Portage `327efffc9` on the
atlas `g16_validate` shape (`BINPKG_FORMAT="zip"`, `BINPKG_COMPRESS="zstdd"`,
2026-12-24) prints both warnings on stderr.

Expected value: Portage's two messages on stderr, once each; valid settings
stay silent.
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
    (repo / "profiles/repo_name").write_text("t1315\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/arch.list").write_text("amd64\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1315\n\n[t1315]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1")

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES",
        "BINPKG_FORMAT", "BINPKG_COMPRESS",
    ):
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


def test_invalid_binpkg_format_and_compress_warn_once(emerge_binary, tree):
    cfg, env = tree
    (cfg / "etc/portage/make.conf").write_text(
        'BINPKG_FORMAT="zip"\nBINPKG_COMPRESS="zstdd"\n'
    )
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert (
        "!!! BINPKG_FORMAT contains invalid or unsupported format: zip"
        in result.stderr
    ), result.stderr
    assert (
        "!!! BINPKG_COMPRESS contains invalid or unsupported compression method: zstdd"
        in result.stderr
    ), result.stderr
    assert result.stderr.count("BINPKG_FORMAT contains") == 1, result.stderr
    assert result.stderr.count("BINPKG_COMPRESS contains") == 1, result.stderr


def test_valid_binpkg_format_and_compress_stay_silent(emerge_binary, tree):
    cfg, env = tree
    (cfg / "etc/portage/make.conf").write_text(
        'BINPKG_FORMAT="xpak"\nBINPKG_COMPRESS="gzip"\n'
    )
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "BINPKG_FORMAT contains" not in result.stderr, result.stderr
    assert "BINPKG_COMPRESS contains" not in result.stderr, result.stderr
