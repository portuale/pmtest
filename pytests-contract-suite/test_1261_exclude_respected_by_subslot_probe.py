"""Backlog #1261: `--exclude` is respected by the sub-slot probe and reported.

Expected behaviour, from Portage 3.0.84 (atlas fixture `g9_probeopts`,
2026-12-24, and `_slot_change_probe` in `lib/_emerge/depgraph.py`):
`--exclude dev-libs/b` keeps the installed `dev-libs/b-1` in place and installs
only `dev-libs/a-1`; portuale warns that the excluded package's ebuild moved
slot.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, slot="0", rdepend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg = repo / CATEGORY / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, slot="0"):
    vdb = root / "var/db/pkg" / CATEGORY / name
    vdb.mkdir(parents=True)
    fields = {
        "CATEGORY": CATEGORY,
        "PF": name,
        "SLOT": slot,
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "RDEPEND": "",
        "USE": "",
        "IUSE": "",
        "repository": "t1261",
    }
    for key, value in fields.items():
        (vdb / key).write_text(value + "\n")


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1261\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1261\n\n[t1261]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "a-1", rdepend="dev-libs/b:=")
    _ebuild(repo, "b-1", slot="0/2")
    write_repo_categories(repo)
    _installed(root, "b-1", slot="0/1")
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
def test_exclude_keeps_a_moved_child_and_warns(emerge_binary, env, solver):
    rc, out, rows = _run(
        emerge_binary, env, *solver, "--exclude", "dev-libs/b", "dev-libs/a"
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild  N") and "dev-libs/a-1" in rows[0], out
    assert "dev-libs/b-1" not in "\n".join(rows), out
    assert "--exclude" in out, out
    assert "dev-libs/b-1" in out and "0/1" in out and "0/2" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_without_exclude_the_moved_child_is_rebuilt(emerge_binary, env, solver):
    rc, out, rows = _run(emerge_binary, env, *solver, "dev-libs/a")
    assert rc == 0, out
    assert len(rows) == 2, out
    assert any("dev-libs/b-1" in row and "rR" in row for row in rows), out
    assert any("dev-libs/a-1" in row and " N " in row for row in rows), out
    assert "--exclude" not in out, out
