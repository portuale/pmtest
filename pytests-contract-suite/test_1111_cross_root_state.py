"""Backlog #1111: each root's installed state applies to that root only.

`con` is built against `lib` (`:=`, in `RDEPEND` and `DEPEND`) and may be
installed in the target root (`ROOT`), in the running root, or in both, with a
different `lib` in each. The slot-operator rebuilds and the pins of installed
reverse dependencies of one root must not reach the other.

Oracle: Portage 3.0.84 on the same trees, the running root's vdb and world
bind-mounted over `/var` in a private mount namespace. Every expected row set
below is its `-puD --with-bdeps=y @world` merge list.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario
from test_1110_cross_root_build_and_run_dep import _package

PREFIX = "p1111"
LIB = f"{CATEGORY}/{PREFIX}lib"
CON = f"{CATEGORY}/{PREFIX}con"


def _install(root, name, version, deps, slot="0"):
    vdb = root / "var/db/pkg" / CATEGORY / f"{PREFIX}{name}-{version}"
    vdb.mkdir(parents=True)
    record = dict(
        SLOT=slot, EAPI="8", repository="t1073", CATEGORY=CATEGORY,
        PF=f"{PREFIX}{name}-{version}", KEYWORDS="amd64", CONTENTS="",
        COUNTER="1", USE="", IUSE="",
    )
    record.update(deps)
    for key, value in record.items():
        (vdb / key).write_text(f"{value}\n" if value else "")


def _lib(sub):
    """`lib-<sub>`, installed in sub-slot `sub`."""
    return ("lib", str(sub), {}, f"0/{sub}")


# `lib-1` as the pin cases install it, without a sub-slot.
LIB_1 = ("lib", "1", {}, "0")


def _con(sub):
    """`con` as built against `lib` of sub-slot `sub`."""
    atom = f"{LIB}:0/{sub}="
    return ("con", "1", {"RDEPEND": atom, "DEPEND": atom}, "0")


# The `con` whose dependency only holds the old `lib`.
PINNED = ("con", "1", {"RDEPEND": f"<{LIB}-2"}, "0")
APP = ("app", "1", {"RDEPEND": CON, "DEPEND": CON}, "0")
APP_LIB = ("app", "1", {"DEPEND": LIB}, "0")

SLOTS = "slot-operator"
PINS = "pinned"

# (tree shape, target vdb, running vdb, target world, running world, rows)
CASES = {
    # The target's `lib` moves; the running root already has the new one.
    "target-rebuild": (
        SLOTS, [_lib(1), _con(1), APP], [_lib(2), _con(2)], ["app"], [],
        {("lib", "target"), ("con", "target")},
    ),
    # The running root's `lib` moves; the target already has the new one.
    "running-rebuild": (
        SLOTS, [_lib(2), _con(2), APP], [_lib(1), _con(1)], ["app"], [],
        {("lib", "running"), ("con", "running")},
    ),
    "both-rebuild": (
        SLOTS, [_lib(1), _con(1), APP], [_lib(1), _con(1)], ["app"], [],
        {("lib", "target"), ("con", "target"),
         ("lib", "running"), ("con", "running")},
    ),
    # A pin of the target root does not hold the running root back.
    "target-pin": (
        PINS, [LIB_1, PINNED], [LIB_1], ["con", "lib", "app"], [],
        {("lib", "running"), ("app", "target")},
    ),
    "target-pin-installed-app": (
        PINS, [LIB_1, PINNED, APP_LIB], [LIB_1], ["con", "app"], ["lib"],
        {("lib", "running")},
    ),
    # A pin of the running root does not hold the target root back.
    "running-pin": (
        PINS, [LIB_1], [LIB_1, PINNED], ["lib"], ["con", "lib"],
        {("lib", "target")},
    ),
    # A pin of the running root still holds the running root back, also when
    # only the running root's world reaches the pinning package.
    "running-pin-holds": (
        PINS, [LIB_1], [LIB_1, PINNED], ["app"], ["con", "lib"],
        {("app", "target")},
    ),
}


def _lib_ebuild(repo, version, slot):
    """`lib-<version>` in `SLOT` `slot`, with its md5-cache entry."""
    text = (
        f'EAPI=8\nDESCRIPTION="lib"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
    )
    package = repo / CATEGORY / f"{PREFIX}lib"
    package.mkdir(parents=True, exist_ok=True)
    (package / f"{PREFIX}lib-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{PREFIX}lib-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=lib\nEAPI=8\nKEYWORDS=amd64\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _tree(repo, shape):
    for version in ("1", "2"):
        _lib_ebuild(repo, version, f"0/{version}" if shape == SLOTS else "0")
    if shape == SLOTS:
        built = f"{LIB}:="
        _package(repo, f"{PREFIX}con", {"RDEPEND": built, "DEPEND": built})
        _package(repo, f"{PREFIX}app", APP[2])
    else:
        _package(repo, f"{PREFIX}con", PINNED[2])
        _package(repo, f"{PREFIX}app", APP_LIB[2])


def _populate(base, installed, world):
    for directory in ("var/db/pkg", "var/lib/portage"):
        (base / directory).mkdir(parents=True, exist_ok=True)
    (base / "var/lib/portage/world").write_text(
        "".join(f"{CATEGORY}/{PREFIX}{name}\n" for name in world)
    )
    for name, version, deps, slot in installed:
        _install(base, name, version, deps, slot)


def _rows(out, running):
    """The `(package, root)` pairs of the merge list."""
    return sorted(
        (
            line.split("] ")[1].split()[0].split("/")[1].removeprefix(PREFIX)[:3],
            "running" if f"to {running}" in line else "target",
        )
        for line in out.splitlines()
        if line.startswith("[ebuild")
    )


@pytest.mark.parametrize("case", CASES)
def test_installed_state_stays_in_its_root(emerge_binary, tmp_path, case):
    shape, target, running_vdb, world, running_world, expected = CASES[case]
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _tree(repo, shape)
    write_repo_categories(repo)
    running = tmp_path / "running"
    _populate(root, target, world)
    _populate(running, running_vdb, running_world)
    env["PORTAGE_RUNNING_ROOT"] = str(running)

    rc, out = _emerge(
        emerge_binary, env, "-p", "-uD", "--with-bdeps=y", "@world"
    )

    assert rc == 0, out
    assert _rows(out, running) == sorted(expected), out


@pytest.mark.parametrize("line", ["*{}", "{}"], ids=["system", "profile"])
def test_the_running_root_has_its_own_base_set(emerge_binary, tmp_path, line):
    """#1452: the pinning package is in the base set of the running root's
    profile only. The update of `lib` there would break it, so it is held."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _tree(repo, PINS)
    write_repo_categories(repo)
    running = tmp_path / "running"
    _populate(root, [LIB_1], ["app"])
    _populate(running, [LIB_1, PINNED], [])
    with (repo / "metadata/layout.conf").open("a") as layout:
        layout.write("profile-formats = profile-set\n")
    host_profile = repo / "profiles/host"
    host_profile.mkdir()
    for name in ("make.defaults", "eapi"):
        (host_profile / name).write_text((repo / "profiles/default" / name).read_text())
    (host_profile / "parent").write_text("../default\n")
    (host_profile / "packages").write_text(line.format(CON) + "\n")
    (running / "etc/portage").mkdir(parents=True)
    (running / "etc/portage/make.profile").symlink_to(host_profile)
    env["PORTAGE_RUNNING_ROOT"] = str(running)

    rc, out = _emerge(
        emerge_binary, env, "-p", "-uD", "--with-bdeps=y", "@world"
    )

    assert rc == 0, out
    assert _rows(out, running) == [("app", "target")], out
