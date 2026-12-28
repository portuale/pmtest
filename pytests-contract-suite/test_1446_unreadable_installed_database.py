"""#1446: a category of the installed-package database that cannot be listed.

Its packages would read as not installed: `--depclean` would remove what they
need. The command stops and names the directory."""

import os

import pytest

from playground_support import Playground

EBUILDS = {
    "dev-libs/lib-1": {"EAPI": "8"},
    "app-misc/user-1": {"EAPI": "8", "RDEPEND": "dev-libs/lib"},
}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
@pytest.mark.parametrize(
    "args",
    [["--pretend", "--depclean"], ["--pretend", "dev-libs/lib"], ["--pretend", "--unmerge", "dev-libs/lib"]],
    ids=["depclean", "merge", "unmerge"],
)
def test_an_unlistable_category_stops_the_command(emerge_binary, tmp_path, args):
    world = Playground(
        tmp_path, emerge_binary, ebuilds=EBUILDS, installed=EBUILDS, world=["app-misc/user"]
    )
    (category,) = tmp_path.rglob("var/db/pkg/app-misc")
    category.chmod(0)
    try:
        got = world.run(*args)
    finally:
        category.chmod(0o755)
    assert got.returncode == 1, got.out
    assert "The installed-package database cannot be read" in got.out
    assert "var/db/pkg/app-misc" in got.out
