"""Backlog #1172: `--onlydeps` merges the dependencies of the requested
packages, not the packages, so what a run executes is what `-pv` lists. A
requested package that another package in the plan depends on is still merged.
Nothing is recorded in `world`.

Temporary roots and a generated repository. The oracle is the installed
database, the binary package directory, the resume list and the printed rows.
"""

import hashlib
import json
import re
import shlex
import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)
from test_1167_remote_unmerge import _mrg

APP = f"{CATEGORY}/p1172app"
LIB = f"{CATEGORY}/p1172lib"


def _setup(tmp_path):
    """An application with one runtime dependency, and a package that dies
    while installing together with an application that needs it."""
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1172app", "1", LIB)
    _ebuild(repo, "p1172lib", "1")
    _ebuild(repo, "p1172bad", "1")
    bad = repo / CATEGORY / "p1172bad/p1172bad-1.ebuild"
    bad.write_text(bad.read_text().replace("dodir", "die refused; dodir"))
    cache = repo / "metadata/md5-cache" / CATEGORY / "p1172bad-1"
    cache.write_text(
        re.sub(r"_md5_=\w+", "_md5_=" + hashlib.md5(bad.read_bytes()).hexdigest(),
               cache.read_text())
    )
    _ebuild(repo, "p1172broken", "1", f"{LIB} {CATEGORY}/p1172bad")
    write_repo_categories(repo)
    return client, env


def _rows(out):
    """The cpvs of the merge-list rows."""
    return [
        m.group(1)
        for m in re.finditer(r"^\[(?:ebuild|binary)[^\]]*\] +([^\s:]+)", out, re.M)
    ]


def _assert_only_lib(root, out):
    assert _installed(root, "p1172lib-1"), out
    assert not _installed(root, "p1172app-1"), out
    assert "Recording" not in out, out
    assert (root / "var/lib/portage/world").read_text() == "", out


def _binpkgs(emerge_binary, env):
    for name in (APP, LIB):
        rc, out = _emerge(
            emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps", name
        )
        assert rc == 0, out


@pytest.mark.parametrize(
    "extra",
    [[], ["--verbose"], ["--jobs=2"], ["--keep-going"], ["--usepkg"], ["--getbinpkg"]],
    ids=["plain", "verbose", "jobs", "keep-going", "usepkg", "getbinpkg"],
)
def test_only_the_dependencies_are_merged(emerge_binary, tmp_path, extra):
    root, env = _setup(tmp_path)
    if extra in (["--usepkg"], ["--getbinpkg"]):
        _binpkgs(emerge_binary, env)
    rc, shown = _emerge(emerge_binary, env, "--pretend", "--onlydeps", *extra, APP)
    assert rc == 0, shown
    assert _rows(shown) == [f"{LIB}-1"], shown

    rc, out = _emerge(emerge_binary, env, "--onlydeps", *extra, APP)
    assert rc == 0, out
    _assert_only_lib(root, out)
    assert "p1172app" not in out, out


def _ask(emerge_binary, env, *args):
    """A run with `--ask` answered yes; `script` supplies the terminal."""
    argv = shlex.join([str(emerge_binary), "--ask", *args])
    run = subprocess.run(
        [shutil.which("script") or "/usr/bin/script", "-qec", argv, "/dev/null"],
        capture_output=True, text=True, check=False, env=env, input="Yes\n",
        timeout=120,
    )
    return run.returncode, (run.stdout + run.stderr).replace("\r", "")


def test_ask_merges_what_it_showed(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _ask(emerge_binary, env, "--onlydeps", APP)
    assert rc == 0, out
    assert _rows(out) == [f"{LIB}-1"], out
    _assert_only_lib(root, out)


def test_installed_dependencies_leave_nothing_to_merge(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", LIB)
    assert rc == 0, out
    rc, out = _ask(emerge_binary, env, "--onlydeps", APP)
    assert rc == 0, out
    assert "Nothing to merge; quitting." in out, out
    assert "Would you like" not in out, out
    assert not _installed(root, "p1172app-1"), out


def test_a_requested_package_that_is_also_a_dependency_is_merged(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, shown = _emerge(emerge_binary, env, "--pretend", "--onlydeps", APP, LIB)
    assert rc == 0, shown
    assert _rows(shown) == [f"{LIB}-1"], shown
    rc, out = _emerge(emerge_binary, env, "--onlydeps", APP, LIB)
    assert rc == 0, out
    _assert_only_lib(root, out)


def test_buildpkgonly_packages_only_what_it_showed(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", LIB)
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--onlydeps", "--buildpkgonly", APP)
    assert rc == 0, out
    assert not list((tmp_path / "pkgdir").rglob("p1172app*")), out


def test_resume_does_not_bring_the_requested_package_back(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    broken = f"{CATEGORY}/p1172broken"
    rc, out = _emerge(emerge_binary, env, "--onlydeps", broken)
    assert rc != 0, out
    saved = json.loads((root / "var/cache/edb/mtimedb").read_text())["resume"]
    names = [row[2] for row in saved["mergelist"]]
    assert f"{broken}-1" not in names, names
    rc, out = _emerge(emerge_binary, env, "--resume", "--skipfirst")
    assert not _installed(root, "p1172broken-1"), out


def test_keep_going_leaves_the_requested_packages_out(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--onlydeps", "--keep-going",
        f"{CATEGORY}/p1172broken", APP,
    )
    assert rc != 0, out
    assert _installed(root, "p1172lib-1"), out
    assert not _installed(root, "p1172broken-1"), out
    assert not _installed(root, "p1172app-1"), out


def test_a_requested_package_its_dependency_needs_is_merged(emerge_binary, tmp_path):
    """The dependency's own dependency on the requested package keeps it."""
    root, env = _setup(tmp_path)
    repo = tmp_path / "repo"
    host = f"{CATEGORY}/p1172host"
    _ebuild(repo, "p1172plugin", "1", host)
    _ebuild(repo, "p1172host", "1")
    for name, keys in (("p1172host", {"PDEPEND": f"{CATEGORY}/p1172plugin"}),):
        ebuild = repo / CATEGORY / name / f"{name}-1.ebuild"
        cache = repo / "metadata/md5-cache" / CATEGORY / f"{name}-1"
        lines = "".join(f'{k}="{v}"\n' for k, v in keys.items())
        ebuild.write_text(ebuild.read_text() + lines)
        text = re.sub(
            r"_md5_=\w+",
            "_md5_=" + hashlib.md5(ebuild.read_bytes()).hexdigest(),
            cache.read_text(),
        )
        cache.write_text(text + "".join(f"{k}={v}\n" for k, v in keys.items()))
    rc, shown = _emerge(emerge_binary, env, "--pretend", "--onlydeps", host)
    assert rc == 0, shown
    assert sorted(_rows(shown)) == [f"{host}-1", f"{CATEGORY}/p1172plugin-1"], shown
    rc, out = _emerge(emerge_binary, env, "--onlydeps", host)
    assert rc == 0, out
    assert _installed(root, "p1172host-1"), out
    assert _installed(root, "p1172plugin-1"), out
    assert (root / "var/lib/portage/world").read_text() == "", out


@pytest.mark.parametrize("extra", [[], ["--verbose"]], ids=["plain", "verbose"])
def test_a_remote_install_merges_only_the_dependencies(
    emerge_binary, mrg_binary, tmp_path, extra
):
    client, env = _setup(tmp_path)
    _binpkgs(emerge_binary, env)
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client,
        "--getbinpkgonly", "--onlydeps", *extra, APP,
    )
    assert rc == 0, out
    assert _installed(client, "p1172lib-1"), out
    assert not _installed(client, "p1172app-1"), out
    world = client / "var/lib/portage/world"
    assert not world.exists() or world.read_text() == "", out
