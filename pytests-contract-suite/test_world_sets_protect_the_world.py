"""What `@world` protects does not depend on where a set is defined.

Expected behaviour from the charter (an installed program keeps working) and
from `_sets/__init__.py`: a set of `sets.conf` and a file in
`etc/portage/sets` are both package sets, and `world_sets` may name either.
Anything that decides what to keep stops when it cannot read a set.
"""

import pytest

from small_world_support import SmallWorld

EBUILDS = [
    {"cpv": "app-misc/a-1"},
    {"cpv": "app-misc/a-2"},
    {"cpv": "app-misc/b-1", "rdepend": "=app-misc/a-1"},
    {"cpv": "app-misc/c-1"},
    {"cpv": "app-misc/orphan-1"},
]


@pytest.fixture
def world(emerge_binary, tmp_path):
    w = SmallWorld(tmp_path, emerge_binary, EBUILDS)
    w.install("app-misc/a-1")
    w.install("app-misc/b-1", rdepend="=app-misc/a-1")
    w.install("app-misc/c-1")
    w.install("app-misc/orphan-1")
    return w


def _define(world, where):
    portage = world.cfg / "etc/portage"
    if where == "file":
        (portage / "sets").mkdir()
        (portage / "sets/mine").write_text("app-misc/b\n")
    else:
        (portage / "sets.conf").write_text(
            "[mine]\nclass = portage.sets.base.DummyPackageSet\npackages = app-misc/b\n"
        )


def _select(world, atoms="", sets=""):
    lib = world.root / "var/lib/portage"
    (lib / "world").write_text(atoms)
    (lib / "world_sets").write_text(sets)


DEFINED = pytest.mark.parametrize("where", ["file", "sets.conf"])


@DEFINED
def test_an_upgrade_that_breaks_a_set_member_is_refused(world, where):
    _define(world, where)
    _select(world, sets="@mine\n")
    run = world.run("--oneshot", ">=app-misc/a-2")
    assert run.returncode == 1, run.stdout + run.stderr
    assert "app-misc/b-1" in run.stdout + run.stderr


@DEFINED
def test_depclean_keeps_the_set_members_and_what_they_need(world, where):
    _define(world, where)
    _select(world, atoms="app-misc/c\n", sets="@mine\n")
    run = world.run("--depclean")
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    removed = out.split("These are the packages that would be unmerged", 1)[1]
    assert "app-misc/orphan" in removed, out
    for kept in ("app-misc/a", "app-misc/b", "app-misc/c"):
        assert kept not in removed.split("All selected packages", 1)[0], out


@DEFINED
def test_a_set_can_be_unmerged_by_name(world, where):
    _define(world, where)
    run = world.run("--unmerge", "@mine")
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =app-misc/b-1" in out, out


@pytest.mark.parametrize(
    "args",
    [["@world"], ["@selected"], ["--depclean"], ["--oneshot", ">=app-misc/a-2"]],
    ids=["world", "selected", "depclean", "oneshot"],
)
@pytest.mark.parametrize("name", ["world", "world_sets"])
def test_an_unreadable_world_stops_the_run(world, args, name):
    _select(world, atoms="app-misc/b\n")
    path = world.root / "var/lib/portage" / name
    path.unlink()
    path.mkdir()
    run = world.run(*args)
    assert run.returncode == 1, run.stdout + run.stderr
    assert str(path) in run.stderr, run.stderr
    assert "[ebuild" not in run.stdout, run.stdout


def test_a_missing_set_is_named_and_the_others_still_protect(world):
    """A stale name must not block every merge, nor hide the sets after it."""
    _define(world, "file")
    _select(world, sets="@gone\n@mine\n")
    harmless = world.run("--oneshot", "app-misc/c")
    assert harmless.returncode == 0, harmless.stdout + harmless.stderr
    assert "set 'gone' not found" in harmless.stderr
    breaking = world.run("--oneshot", ">=app-misc/a-2")
    assert breaking.returncode == 1, breaking.stdout + breaking.stderr


def test_depclean_stops_at_a_missing_set(world):
    _define(world, "file")
    _select(world, sets="@gone\n@mine\n")
    run = world.run("--depclean")
    assert run.returncode == 1, run.stdout + run.stderr
    assert "set 'gone' not found" in run.stderr
