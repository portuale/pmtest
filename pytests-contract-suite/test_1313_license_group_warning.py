"""Backlog #1313: an undefined or circular license group is reported.

Portage `LicenseManager._expandLicenseToken`
(`lib/portage/package/ebuild/_config/LicenseManager.py:93-117`) prints
`Circular license group reference detected in '<name>'` and
`Undefined license group '<name>'` during config expansion. Pinned Portage
`327efffc9` (`emerge --pretend --color=n` on the atlas `g16_lic` shape,
2026-12-24) keeps the package visible when MIT is accepted and prints the
warning on stderr once per group.

Expected value: Portage's message text and one `license group` warning on
stderr; a defined group stays silent.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, metadata):
    package, version = name.rsplit("-", 1)
    extra = "".join(f'{key}="{value}"\n' for key, value in metadata.items())
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\n{extra}'
    )
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    cache_extra = "".join(f"{key}={value}\n" for key, value in metadata.items())
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n{cache_extra}"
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
    (repo / "profiles/repo_name").write_text("t1313\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/license_groups").write_text("EULA TEST\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1313\n\n[t1313]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1", {"LICENSE": "MIT"})

    env = dict(os.environ)
    for key in ("ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "ACCEPT_LICENSE"):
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


def test_undefined_license_group_warns_once(emerge_binary, tree):
    _, cfg, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-* @NOPE MIT"\n')
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "Undefined license group 'NOPE'" in result.stderr, result.stderr
    assert result.stderr.count("license group") == 1, result.stderr


def test_circular_license_group_warns_once(emerge_binary, tree):
    repo, cfg, env = tree
    (repo / "profiles/license_groups").write_text("A @B\nB @A MIT\n")
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-* @A"\n')
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "Circular license group reference detected in 'A'" in result.stderr, result.stderr
    assert result.stderr.count("Circular license group reference") == 1, result.stderr


def test_defined_license_group_stays_silent(emerge_binary, tree):
    repo, cfg, env = tree
    (repo / "profiles/license_groups").write_text("A MIT\n")
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-* @A"\n')
    result = _emerge(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/a-1" in result.stdout, result.stdout
    assert "license group" not in result.stderr, result.stderr
