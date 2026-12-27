"""Backlog #1176: a plan with a blocker nothing can solve is refused by every
run that would act on it, whether or not the run printed its merge list first.

`emerge app` without `--pretend`, `--ask`, `--tree` or `--verbose` merged `app`
beside a package it hard-blocks and returned 0. Portage 3.0.84 prints the list
and the error and returns 1: `_emerge/depgraph.py`, `_show_unsatisfied_blockers`
calls `_show_merge_list`.

The same holds for the pass `--keep-going` makes after a failure: a package that
needed the failed one to take a blocked version away must not be merged.

Temporary roots and a generated repository. The oracle is the installed
database, the files under the root and the printed rows.
"""

import hashlib
import json
import shlex
import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)
from test_1167_remote_unmerge import _mrg

APP = f"{CATEGORY}/p1176app"
LIB = f"{CATEGORY}/p1176lib"
OLD = f"{CATEGORY}/p1176old"


def _ebuild(repo, name, version="1", die_in=None, **keys):
    """One tree ebuild with its md5-cache entry. `c/` names the category.
    `die_in` names a phase that fails."""
    pf = f"{name}-{version}"
    keys = {k: v.replace("c/", f"{CATEGORY}/") for k, v in keys.items()}
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        + "".join(f'{k}="{v}"\n' for k, v in keys.items())
        + "S=${WORKDIR}\nsrc_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v-${PV} || die\n}\n'
    )
    phases = "install"
    if die_in:
        text += f"pkg_{die_in}() {{ die refused; }}\n"
        phases = f"install {die_in}"
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={phases}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        "SLOT=0\n"
        + "".join(f"{k}={v}\n" for k, v in keys.items())
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(emerge_binary, tmp_path, ebuilds, installed, world=()):
    """`ebuilds` is `(name, version, keys)`; `installed` is a list of `pf`,
    `world` a list of names."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name, version, keys in ebuilds:
        _ebuild(repo, f"p1176{name}", version, **keys)
    write_repo_categories(repo)
    for pf in installed:
        rc, out = _emerge(
            emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1176{pf}"
        )
        assert rc == 0, out
    (root / "var/lib/portage/world").write_text(
        "".join(f"{CATEGORY}/p1176{name}\n" for name in world)
    )
    return root, env


def _state(root):
    """What a merge or an unmerge changes: the installed database, the merged
    files and the world file."""
    paths = [p for top in ("var/db/pkg", "usr") for p in (root / top).rglob("*")]
    world = root / "var/lib/portage/world"
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in [*paths, world]
    }


def _binpkgs(emerge_binary, env, *names):
    for name in names:
        rc, out = _emerge(
            emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps", name
        )
        assert rc == 0, out


def _assert_names_the_blocker(out, blocker, blocked):
    """The output has a `blocks` row naming both sides."""
    rows = [l for l in out.splitlines() if l.startswith("[blocks B")]
    assert any(blocker in r and blocked in r for r in rows), out


# name: (ebuilds, installed, world, atoms, (blocking, blocked))
CASES = {
    # Both sides are new.
    "both_new": (
        [
            ("app", "1", {"RDEPEND": "c/p1176lib !!c/p1176old"}),
            ("lib", "1", {"RDEPEND": "c/p1176old"}),
            ("old", "1", {}),
        ],
        [],
        [],
        [APP],
        ("p1176app", "p1176old"),
    ),
    # The blocked package is installed and the world keeps it.
    "installed_blocked": (
        [("app", "1", {"RDEPEND": "!c/p1176old"}), ("old", "1", {})],
        ["old-1"],
        ["old"],
        [APP],
        ("p1176app", "p1176old"),
    ),
    # The blocker is declared by the installed package.
    "installed_blocker": (
        [("app", "1", {}), ("old", "1", {"RDEPEND": "!c/p1176app"})],
        ["old-1"],
        ["old"],
        [APP],
        ("p1176old", "p1176app"),
    ),
}

FLAGS = {
    "plain": [],
    "oneshot": ["--oneshot"],
    "quiet": ["--quiet"],
    "quiet_build": ["--quiet-build"],
    "jobs": ["--jobs=2"],
    "keep_going": ["--keep-going"],
    "fetchonly": ["--fetchonly"],
    "usepkg": ["--usepkg"],
    "usepkgonly": ["--usepkgonly"],
    "getbinpkg": ["--getbinpkg"],
    "pubgrub": ["--solver=pubgrub"],
    "verbose": ["--verbose"],
    "tree": ["--tree"],
}


@pytest.mark.parametrize("flags", FLAGS)
@pytest.mark.parametrize("case", CASES)
def test_the_run_is_refused(emerge_binary, tmp_path, case, flags):
    ebuilds, installed, world, atoms, (blocker, blocked) = CASES[case]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    if flags in ("usepkg", "usepkgonly", "getbinpkg"):
        _binpkgs(emerge_binary, env, *(f"{CATEGORY}/p1176{n}" for n, _, _ in ebuilds))
    before = _state(root)
    binpkgs = sorted((tmp_path / "pkgdir").rglob("*.tbz2"))
    rc, out = _emerge(emerge_binary, env, *FLAGS[flags], *atoms)
    assert rc == 1, out
    assert _state(root) == before, out
    assert sorted((tmp_path / "pkgdir").rglob("*.tbz2")) == binpkgs, out
    _assert_names_the_blocker(out, blocker, blocked)
    assert "cannot be" in out, out


def test_buildpkgonly_refuses_a_build_time_blocker(emerge_binary, tmp_path):
    """A run that only builds is refused for a blocker of the build itself."""
    ebuilds = [("app", "1", {"DEPEND": "!!c/p1176old"}), ("old", "1", {})]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["old-1"], ["old"])
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, "--buildpkgonly", APP)
    assert rc == 1, out
    assert _state(root) == before, out
    assert not list((tmp_path / "pkgdir").rglob("*.tbz2")), out
    _assert_names_the_blocker(out, "p1176app", "p1176old")


@pytest.mark.parametrize("atoms", [["@world"], ["--update", "--deep", "@world"]])
def test_a_world_update_is_refused(emerge_binary, tmp_path, atoms):
    ebuilds, installed, _, _, _ = CASES["installed_blocked"]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, ["app", "old"])
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, *atoms)
    assert rc == 1, out
    assert _state(root) == before, out
    _assert_names_the_blocker(out, "p1176app", "p1176old")


def test_ask_does_not_prompt_for_a_refused_plan(emerge_binary, tmp_path):
    ebuilds, installed, world, atoms, _ = CASES["installed_blocked"]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    before = _state(root)
    argv = shlex.join([str(emerge_binary), "--ask", *atoms])
    run = subprocess.run(
        [shutil.which("script") or "/usr/bin/script", "-qec", argv, "/dev/null"],
        capture_output=True, text=True, check=False, env=env, input="Yes\n",
        timeout=120,
    )
    out = (run.stdout + run.stderr).replace("\r", "")
    assert run.returncode == 1, out
    assert "Would you like" not in out, out
    assert _state(root) == before, out


@pytest.mark.parametrize("case", CASES)
def test_a_json_run_is_refused(emerge_binary, tmp_path, case):
    ebuilds, installed, world, atoms, _ = CASES[case]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, "--json", *atoms)
    assert rc == 1, out
    assert _state(root) == before, out
    # An installed package's blocker has no row in the document.
    if case != "installed_blocker":
        assert '"unsolvable":true' in out, out


@pytest.mark.parametrize("case", CASES)
def test_a_remote_install_is_refused(emerge_binary, mrg_binary, tmp_path, case):
    ebuilds, installed, world, atoms, (blocker, blocked) = CASES[case]
    client, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    _binpkgs(emerge_binary, env, *(f"{CATEGORY}/p1176{n}" for n, _, _ in ebuilds))
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    before = _state(client)
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--getbinpkgonly", *atoms)
    assert rc == 1, out
    assert _state(client) == before, out
    _assert_names_the_blocker(out, blocker, blocked)


def test_a_resumed_list_with_a_blocker_is_refused(emerge_binary, tmp_path):
    ebuilds, installed, world, _, _ = CASES["both_new"]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    mtimedb = root / "var/cache/edb/mtimedb"
    mtimedb.parent.mkdir(parents=True, exist_ok=True)
    mtimedb.write_text(
        json.dumps(
            {
                "resume": {
                    "favorites": [APP],
                    "mergelist": [
                        ["ebuild", f"{root}/", f"{CATEGORY}/p1176{n}-1", "merge"]
                        for n in ("old", "lib", "app")
                    ],
                    "myopts": {},
                }
            }
        )
    )
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 1, out
    assert _state(root) == before, out
    assert "p1176app-1 blocks" in out, out


# `app` cannot stay beside `lib-1`, and `lib-2` fails, so `lib-1` stays. The
# tests name `lib` first, which puts `lib-2` before `app` in the merge list.
def _failing_replacement(blocker, die_in):
    return [
        ("app", "1", {"RDEPEND": f"{blocker}<c/p1176lib-2"}),
        ("lib", "1", {}),
        ("lib", "2", {"die_in": die_in}),
        ("old", "1", {}),
    ]


@pytest.mark.parametrize("flags", [[], ["--jobs=2"], ["--usepkg"]],
                         ids=["serial", "jobs", "usepkg"])
def test_keep_going_leaves_out_what_the_failure_blocks(
    emerge_binary, tmp_path, flags
):
    ebuilds = _failing_replacement("!!", "preinst")
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["lib-1"], ["lib"])
    if flags == ["--usepkg"]:
        _binpkgs(emerge_binary, env, APP, f"={LIB}-2", OLD)
    rc, shown = _emerge(
        emerge_binary, env, "--pretend", "--keep-going", *flags, LIB, APP, OLD
    )
    assert rc == 0, shown
    rc, out = _emerge(emerge_binary, env, "--keep-going", *flags, LIB, APP, OLD)
    assert rc == 1, out
    assert _installed(root, "p1176lib-1"), out
    assert not _installed(root, "p1176lib-2"), out
    assert not _installed(root, "p1176app-1"), out
    assert _installed(root, "p1176old-1"), out
    assert f"{APP}-1" in out and "blocks" in out, out


def test_keep_going_remote_leaves_out_what_the_failure_blocks(
    emerge_binary, mrg_binary, tmp_path
):
    ebuilds = _failing_replacement("!!", "preinst")
    client, env = _setup(emerge_binary, tmp_path, ebuilds, ["lib-1"], ["lib"])
    _binpkgs(emerge_binary, env, APP, f"={LIB}-2", OLD)
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client,
        "--getbinpkgonly", "--keep-going", LIB, APP, OLD,
    )
    assert rc != 0, out
    assert _installed(client, "p1176lib-1"), out
    assert not _installed(client, "p1176app-1"), out
    assert _installed(client, "p1176old-1"), out


def test_keep_going_leaves_out_what_a_skipped_removal_blocks(
    emerge_binary, tmp_path
):
    """Both applications block `old`, so it is removed once both are merged.
    One fails: `old` stays, and the other must not be merged beside it."""
    ebuilds = [
        ("app", "1", {"RDEPEND": "!c/p1176old"}),
        ("lib", "1", {"RDEPEND": "!c/p1176old", "die_in": "preinst"}),
        ("old", "1", {}),
    ]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["old-1"])
    rc, out = _emerge(emerge_binary, env, "--keep-going", LIB, APP)
    assert rc == 1, out
    assert _installed(root, "p1176old-1"), out
    assert not _installed(root, "p1176lib-1"), out
    assert not _installed(root, "p1176app-1"), out


@pytest.mark.parametrize("case", CASES)
def test_the_preview_is_unchanged(emerge_binary, tmp_path, case):
    """`--pretend` refused these plans already."""
    ebuilds, installed, world, atoms, (blocker, blocked) = CASES[case]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    rc, out = _emerge(emerge_binary, env, "--pretend", *atoms)
    assert rc == 1, out
    _assert_names_the_blocker(out, blocker, blocked)


@pytest.mark.parametrize("flags", [f for f in FLAGS if f != "usepkgonly"])
def test_a_slot_conflict_is_refused(emerge_binary, tmp_path, flags):
    """Two packages pin different versions of one slot."""
    ebuilds = [
        ("app", "1", {"RDEPEND": "=c/p1176lib-1"}),
        ("old", "1", {"RDEPEND": "=c/p1176lib-2"}),
        ("lib", "1", {}),
        ("lib", "2", {}),
    ]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, [])
    if flags in ("usepkg", "getbinpkg"):
        _binpkgs(emerge_binary, env, APP, OLD, f"={LIB}-1", f"={LIB}-2")
    before = _state(root)
    binpkgs = sorted((tmp_path / "pkgdir").rglob("*.tbz2"))
    rc, out = _emerge(emerge_binary, env, *FLAGS[flags], APP, OLD)
    assert rc == 1, out
    assert _state(root) == before, out
    assert sorted((tmp_path / "pkgdir").rglob("*.tbz2")) == binpkgs, out
    assert "slot conflict" in out, out
    assert "p1176lib-1" in out and "p1176lib-2" in out, out
