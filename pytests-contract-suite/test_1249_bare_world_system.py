"""Backlog #1249: bare `world` and `system` arguments mean `@world` and `@system`.

Expected from Portage 3.0.84 on atlas fixture `g8_world` (2026-12-24):
`emerge --pretend --update world` treats `world` like `@world` and plans the
upgrade; `system` likewise names the profile's system set. A plain package
name with no matching ebuild stays an ordinary resolution error.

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
        ("repository", "t1249"),
    ):
        (vdb / key).write_text(value + "\n")


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1249\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "profiles/default/packages").write_text("*sys-apps/sysp\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1249\n\n[t1249]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    for cp in ("dev-libs/a-2", "sys-apps/sysp-1"):
        _ebuild(repo, cp)
    write_repo_categories(repo)
    _installed(root, "dev-libs/a-1")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("dev-libs/a\n")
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


def test_bare_world_matches_at_world(emerge_binary, env):
    bare = _run(emerge_binary, env, ["--update", "world"])
    at = _run(emerge_binary, env, ["--update", "@world"])
    for run in (bare, at):
        out = run.stdout + run.stderr
        assert run.returncode == 0, out
        rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
        assert "dev-libs/a-2" in rows, out
    assert bare.stdout.splitlines() == at.stdout.splitlines()


def test_bare_system_matches_at_system(emerge_binary, env):
    bare = _run(emerge_binary, env, ["--update", "system"])
    at = _run(emerge_binary, env, ["--update", "@system"])
    for run in (bare, at):
        out = run.stdout + run.stderr
        assert run.returncode == 0, out
        rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
        assert "sys-apps/sysp-1" in rows, out
        assert "dev-libs/a-2" not in rows, out
    assert bare.stdout.splitlines() == at.stdout.splitlines()


def test_missing_bare_package_is_still_a_resolution_error(emerge_binary, env):
    run = _run(emerge_binary, env, ["--update", "nosuchpkg"])
    out = run.stdout + run.stderr
    assert run.returncode != 0, out
    assert "no ebuilds to satisfy" in out, out
