"""Backlog #1275: built-in dynamic sets expand as command-line arguments.

Expected from Portage 3.0.84 on atlas fixture `g12_sets dynamic`
(2026-12-24): `@module-rebuild`, `@live-rebuild`, `@golang-rebuild`,
`@changed-deps`, `@x11-module-rebuild` and `@unavailable` are configured by
`portage.conf`; each expands and exits 0 instead of failing with
`set '<name>' not found`. The unknown set name stays a real error.

Temporary roots and a generated repository.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, properties=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\nPROPERTIES="{properties}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nPROPERTIES={properties}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cp, properties=""):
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
        ("PROPERTIES", properties),
        ("repository", "t1275"),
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
    (repo / "profiles/repo_name").write_text("t1275\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1275\n\n[t1275]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    for cp in ("app-misc/a-1", "app-misc/a-2", "sys-apps/sysp-1"):
        _ebuild(repo, cp)
    _ebuild(repo, "dev-libs/live-1", properties="live")
    _ebuild(repo, "dev-libs/live-2", properties="live")
    write_repo_categories(repo)
    _installed(root, "app-misc/a-1")
    _installed(root, "dev-libs/live-1", properties="live")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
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


@pytest.mark.parametrize(
    "set_name",
    [
        "@module-rebuild",
        "@live-rebuild",
        "@golang-rebuild",
        "@changed-deps",
        "@x11-module-rebuild",
        "@unavailable",
    ],
)
def test_builtin_dynamic_set_expands_as_an_argument(emerge_binary, env, set_name):
    run = _run(emerge_binary, env, [set_name])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "not found" not in out, out


def test_live_rebuild_selects_the_installed_live_package(emerge_binary, env):
    run = _run(emerge_binary, env, ["@live-rebuild"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "dev-libs/live-2" in rows, out


def test_unknown_set_name_stays_an_error(emerge_binary, env):
    run = _run(emerge_binary, env, ["@no-such-set"])
    assert run.returncode == 1
    assert run.stderr.strip() == "emerge: set 'no-such-set' not found"
