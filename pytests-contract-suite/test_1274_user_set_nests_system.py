"""Backlog #1274: a user set that nests `@system` expands like Portage's.

Expected from Portage 3.0.84 on atlas fixture `g12_sets nested`
(2026-12-24): the user set `mine` holds `@system` and `app-misc/a`; the
profile's `packages` file contributes `sys-apps/sysp`, so the plan has both
`sys-apps/sysp-1` and `app-misc/a-2`. The flat set without `@system` owns
only `app-misc/a-2` (the fixture's control run).

Temporary roots and a generated repository.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cp):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    vdb = root / "var/db/pkg" / category / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", f"{package}-{version}"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("repository", "t1274"),
    ):
        (vdb / key).write_text(value + "\n")


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage/sets").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1274\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "profiles/default/packages").write_text("*sys-apps/sysp\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1274\n\n[t1274]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    for cp in ("app-misc/a-1", "app-misc/a-2", "sys-apps/sysp-1"):
        _ebuild(repo, cp)
    write_repo_categories(repo)
    _installed(root, "app-misc/a-1")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    (cfg / "etc/portage/sets/mine").write_text("@system\napp-misc/a\n")
    (cfg / "etc/portage/sets/flat").write_text("app-misc/a\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _run(emerge_binary, env, args):
    return subprocess.run(
        [str(emerge_binary), "--pretend", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )


def test_user_set_nesting_system_expands_the_system_packages(emerge_binary, env):
    run = _run(emerge_binary, env, ["@mine"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "sys-apps/sysp-1" in rows, out
    assert "app-misc/a-2" in rows, out


def test_flat_user_set_does_not_include_system_packages(emerge_binary, env):
    run = _run(emerge_binary, env, ["@flat"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app-misc/a-2" in rows, out
    assert "sys-apps/sysp-1" not in rows, out
