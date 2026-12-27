"""A conflict with an installed package names what the installed one needs."""

import pytest
from playground_support import Playground


def _world(tmp_path, emerge_binary, *, tree, installed, use="dev-libs/l x"):
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds=tree,
        installed=installed,
        world=["dev-libs/a"],
        config={"package.use": use + "\n"},
    )


@pytest.mark.parametrize("options", [[], ["-uD", "--autounmask=n"]])
def test_a_use_conflict_with_an_installed_parent_is_shown(
    tmp_path, emerge_binary, options
):
    parent = {"RDEPEND": "dev-libs/l[-x]"}
    world = _world(
        tmp_path,
        emerge_binary,
        tree={
            "dev-libs/l-1": {"IUSE": "x"},
            "dev-libs/a-1": parent,
            "dev-libs/b-1": {"RDEPEND": "dev-libs/l[x]"},
        },
        installed={"dev-libs/l-1": {"IUSE": "x"}, "dev-libs/a-1": parent},
    )
    run = world.run("dev-libs/b", *options)
    out = run.stdout + run.stderr
    assert run.returncode == 1
    assert "no ebuilds to satisfy" not in out
    assert "dev-libs/l[x] required by (dev-libs/b-1:0/0::test, ebuild" in out
    assert "dev-libs/l[-x] required by (dev-libs/a-1:0/0::" in out


def test_an_installed_parents_whole_atom_is_shown(tmp_path, emerge_binary):
    parent = {"RDEPEND": "<dev-libs/l-2[-x]"}
    world = _world(
        tmp_path,
        emerge_binary,
        tree={
            "dev-libs/l-1": {"IUSE": "x"},
            "dev-libs/l-2": {"IUSE": "x"},
            "dev-libs/a-1": parent,
            "dev-libs/b-1": {"RDEPEND": ">=dev-libs/l-2[x]"},
        },
        installed={"dev-libs/l-1": {"IUSE": "x"}, "dev-libs/a-1": parent},
    )
    run = world.run("dev-libs/b")
    assert run.returncode == 1
    assert "<dev-libs/l-2[-x] required by (dev-libs/a-1:0/0::" in run.stdout


def test_the_installed_instance_of_a_conflict_is_not_merged(tmp_path, emerge_binary):
    world = _world(
        tmp_path,
        emerge_binary,
        tree={
            "dev-libs/l-1": {"SLOT": "0/1"},
            "dev-libs/l-2": {"SLOT": "0/2"},
            "dev-libs/a-1": {"RDEPEND": "dev-libs/l:="},
            "dev-libs/b-1": {"RDEPEND": "=dev-libs/l-2"},
            "dev-libs/c-1": {"RDEPEND": "=dev-libs/l-1"},
        },
        installed={
            "dev-libs/l-1": {"SLOT": "0/1"},
            "dev-libs/a-1": {"RDEPEND": "dev-libs/l:0/1="},
        },
    )
    run = world.run("dev-libs/b", "dev-libs/c")
    rows = [line for line in run.stdout.splitlines() if line.startswith("[ebuild")]
    assert run.returncode == 1
    assert not [row for row in rows if "dev-libs/l-1" in row], rows
    assert "(dev-libs/l-1:0/1::test, installed in" in run.stdout
    assert "=dev-libs/l-1 required by (dev-libs/c-1:0/0::test, ebuild" in run.stdout
