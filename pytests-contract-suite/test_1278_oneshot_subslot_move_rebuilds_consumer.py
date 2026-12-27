"""Backlog #1278: `--oneshot` on a package whose sub-slot moves rebuilds its
installed consumers.

Expected behaviour, from Portage 3.0.84 (atlas fixture `g12_probe norevbump`,
2026-12-24): `app-misc/a-1` moves `0/1` -> `0/2` without a revbump and the
installed world consumer `app-misc/b-1`, bound to `a:0/1=`, is rebuilt.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "app-misc"


def _ebuild(repo, name, slot="0", rdepend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'DEPEND="{rdepend}"\nRDEPEND="{rdepend}"\n'
    )
    pkg = repo / CATEGORY / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDEPEND={rdepend}\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, slot="0", rdepend=""):
    vdb = root / "var/db/pkg" / CATEGORY / name
    vdb.mkdir(parents=True)
    fields = {
        "CATEGORY": CATEGORY,
        "PF": name,
        "SLOT": slot,
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "DEPEND": rdepend,
        "RDEPEND": rdepend,
        "USE": "",
        "IUSE": "",
        "repository": "t1278",
    }
    for key, value in fields.items():
        (vdb / key).write_text(value + "\n")


def _env(tmp_path, *, moved=True):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1278\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1278\n\n[t1278]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "a-1", slot="0/2" if moved else "0/1")
    _ebuild(repo, "b-1", rdepend="app-misc/a:=")
    write_repo_categories(repo)
    _installed(root, "a-1", slot="0/1")
    _installed(root, "b-1", rdepend="app-misc/a:0/1=")
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text("app-misc/b\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _run(emerge_binary, env, *args):
    result = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    rows = [
        line
        for line in result.stdout.splitlines()
        if line.startswith(("[ebuild", "[binary"))
    ]
    return result.returncode, out, rows


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_oneshot_subslot_move_rebuilds_the_installed_consumer(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path)
    rc, out, rows = _run(
        emerge_binary, env, *solver, "--oneshot", "app-misc/a"
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    assert any("app-misc/a-1" in row and "rR" in row for row in rows), out
    assert any("app-misc/b-1" in row and "rR" in row for row in rows), out
    assert "causing rebuilds" in out, out
    assert "app-misc/a-1" in out and "app-misc/b-1" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_oneshot_without_a_subslot_move_rebuilds_no_consumer(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path, moved=False)
    rc, out, rows = _run(
        emerge_binary, env, *solver, "--oneshot", "app-misc/a"
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild   R") and "app-misc/a-1" in rows[0], out
    assert "app-misc/b-1" not in "\n".join(rows), out
    assert "causing rebuilds" not in out, out
