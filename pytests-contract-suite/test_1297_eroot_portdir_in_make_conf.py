"""Backlog #1297: `${EROOT}` and `${PORTDIR}` in `make.conf` expand.

Portage seeds its `expand_map` before reading `make.globals`, profile
`make.defaults`, and `make.conf`: `EROOT` (`lib/portage/package/ebuild/config.py:470`,
the effective root with a trailing `/`, `LocationsManager.py:402`) and
`PORTDIR` (`config.py:629-631`, `main_repo.location` from `repos.conf`).

Captured with pinned Portage `327efffc9` (2026-12-26) on a scratch tree with
`profiles/info_vars` listing `XX` and `make.conf` `XX="${EROOT}|${PORTDIR}"`:
`emerge --info` exits 0 and prints
`XX="<root>/|<main repo location>"` (for example
`XX="/tmp/.../root/|/tmp/.../repo"`). Charter property 5: paths built from
`$EROOT`/`$PORTDIR` in `make.conf` must point at the real root and main
repository, not at a half-empty string like `"/subdir"`.
"""

import hashlib
import os
import subprocess

import pytest


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1297\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "profiles/info_vars").write_text("XX\nYY\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1297\n\n[t1297]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    text = 'EAPI=8\nDESCRIPTION="b"\nSLOT="0"\nKEYWORDS="amd64"\n'
    pkg = repo / "app-misc/b"
    pkg.mkdir(parents=True)
    (pkg / "b-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True)
    (cache / "b-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=b\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "EROOT",
        "PORTDIR", "XX", "YY",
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


def test_eroot_and_portdir_expand_in_make_conf(emerge_binary, tree):
    repo, cfg, root, env = tree
    (cfg / "etc/portage/make.conf").write_text('XX="${EROOT}|${PORTDIR}"\n')
    result = subprocess.run(
        [emerge_binary, "--info", "--color=n"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    expected = f'XX="{root}/|{repo}"'
    assert expected in result.stdout.splitlines(), result.stdout


def test_paths_from_eroot_and_portdir_are_usable(emerge_binary, tree):
    """`${PORTDIR}` also works when a `make.conf` path setting is built from it."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('PKGDIR="${PORTDIR}/binpkgs"\n')
    result = subprocess.run(
        [emerge_binary, "--info", "--color=n"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f'PKGDIR="{tree[0]}/binpkgs"' in result.stdout.splitlines(), result.stdout


def test_unset_variables_still_expand_to_empty(emerge_binary, tree):
    """Opposite case: arbitrary unset variables do not gain invented values,
    and `${ROOT}` keeps expanding as before."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text(
        'YY=""\nXX="${EROOT}|${YY}|${ROOT}"\n'
    )
    result = subprocess.run(
        [emerge_binary, "--info", "--color=n"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    root = env["ROOT"]
    assert f'XX="{root.rstrip("/")}/||{root}"' in result.stdout.splitlines(), result.stdout
