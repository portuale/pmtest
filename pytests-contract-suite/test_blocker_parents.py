"""An unresolved blocker names who needs the two packages.

The merge list says which packages block each other. The user has to change the
request or the world file, so the message has to lead there.
"""

import pytest
from playground_support import Playground

PLANNED = "ebuild scheduled for merge"
EBUILDS = {
    "dev-libs/a-1": {"RDEPEND": "dev-libs/c"},
    "dev-libs/b-1": {},
    "dev-libs/c-1": {"RDEPEND": "!!dev-libs/b"},
    "dev-libs/d-1": {"RDEPEND": "dev-libs/b"},
}


def _pulled_in_by(stderr):
    """`{package: [needed by, ...]}` as printed."""
    found, current = {}, None
    for line in stderr.splitlines():
        if line.endswith(") pulled in by"):
            current = found.setdefault(line.strip().removesuffix(" pulled in by"), [])
        elif line.startswith("    ") and current is not None:
            current.append(line.strip())
        else:
            current = None
    return found


@pytest.mark.parametrize("solver", ["portage", "pubgrub"])
@pytest.mark.parametrize("options", [[], ["-q"]])
def test_planned_packages_name_their_parents(tmp_path, emerge_binary, solver, options):
    world = Playground(tmp_path, emerge_binary, ebuilds=EBUILDS)
    run = world.run(f"--solver={solver}", *options, "dev-libs/a", "dev-libs/d")
    assert run.returncode == 1
    assert _pulled_in_by(run.stderr) == {
        f"(dev-libs/b-1:0/0::test, {PLANNED})": [
            f"dev-libs/b required by (dev-libs/d-1:0/0::test, {PLANNED})"
        ],
        f"(dev-libs/c-1:0/0::test, {PLANNED})": [
            f"dev-libs/c required by (dev-libs/a-1:0/0::test, {PLANNED})"
        ],
    }


def test_a_requested_package_and_a_world_entry_say_so(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=EBUILDS,
        installed={"dev-libs/b-1": {}},
        world=["dev-libs/b"],
    )
    run = world.run("dev-libs/c")
    found = _pulled_in_by(run.stderr)
    assert run.returncode == 1, run.stdout
    installed = next(key for key in found if key.startswith("(dev-libs/b-1:0/0::"))
    assert ", installed" in installed
    assert found[installed] == ["dev-libs/b required by @selected"]
    assert found[f"(dev-libs/c-1:0/0::test, {PLANNED})"] == ["dev-libs/c (argument)"]


def test_an_installed_package_names_the_installed_ones_that_need_it(
    tmp_path, emerge_binary
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=EBUILDS,
        installed={"dev-libs/b-1": {}, "dev-libs/d-1": {"RDEPEND": "dev-libs/b"}},
        world=["dev-libs/d"],
    )
    run = world.run("dev-libs/c")
    found = _pulled_in_by(run.stderr)
    assert run.returncode == 1, run.stdout
    installed = next(key for key in found if key.startswith("(dev-libs/b-1:0/0::"))
    assert len(found[installed]) == 1
    assert found[installed][0].startswith("(dev-libs/d-1, installed")


def test_the_set_of_a_request_is_named(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=EBUILDS,
        world=["dev-libs/a", "dev-libs/b"],
    )
    run = world.run("@world")
    found = _pulled_in_by(run.stderr)
    assert run.returncode == 1
    assert found[f"(dev-libs/b-1:0/0::test, {PLANNED})"] == [
        "dev-libs/b required by @selected"
    ]
