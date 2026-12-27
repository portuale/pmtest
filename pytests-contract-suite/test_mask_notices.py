"""What a run says about masks: which license or restriction to accept, which
installed packages the configuration masks, which updates a license holds back.

A mask the user is not told of looks like an up-to-date system.
"""

import pytest
from playground_support import Playground

UPDATES = "!!! The following updates are masked by LICENSE changes:\n"
INSTALLED = "!!! The following installed packages are masked:\n"
EVIL = {"LICENSE": "EVIL"}
SOLVERS = ["portage", "pubgrub"]


def _licensed_update(tmp_path, emerge_binary, **changes):
    options = {
        "ebuilds": {"app-misc/a-1": {}, "app-misc/a-2": EVIL},
        "installed": {"app-misc/a-1": {}},
        "config": {"make.conf": 'ACCEPT_LICENSE="* -EVIL"\n'},
        "world": ["app-misc/a"],
    } | changes
    return Playground(tmp_path, emerge_binary, **options)


@pytest.mark.parametrize("solver", SOLVERS)
@pytest.mark.parametrize(
    "request_", [["-uD", "@world"], ["-u", "app-misc/a"], ["-u", "@world"]]
)
def test_an_update_its_license_masks_is_named(
    tmp_path, emerge_binary, solver, request_
):
    world = _licensed_update(tmp_path, emerge_binary)
    run = world.run(f"--solver={solver}", *request_)
    assert run.returncode == 0
    assert (
        f"{UPDATES}- app-misc/a-2::test (masked by: EVIL license(s))\n" in run.stderr
    )
    assert INSTALLED not in run.stderr


@pytest.mark.parametrize(
    "other",
    [
        {"LICENSE": "EVIL", "SLOT": "2"},
        {"LICENSE": "EVIL", "KEYWORDS": "~amd64"},
        {"LICENSE": "GOOD"},
    ],
)
def test_only_the_license_must_hold_the_update_back(tmp_path, emerge_binary, other):
    world = _licensed_update(
        tmp_path,
        emerge_binary,
        ebuilds={"app-misc/a-1": {}, "app-misc/a-2": other},
    )
    assert UPDATES not in world.run("-uD", "@world").stderr


def _masked_installed(tmp_path, emerge_binary, world_atom, metadata, config):
    parent = {"RDEPEND": "dev-libs/a"}
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-1": metadata, "dev-libs/p-1": parent},
        installed={"dev-libs/a-1": metadata, "dev-libs/p-1": parent},
        config=config,
        world=[world_atom],
    )


@pytest.mark.parametrize("world_atom", ["dev-libs/a", "dev-libs/p"])
@pytest.mark.parametrize(
    "metadata, config, reason",
    [
        (EVIL, {"make.conf": 'ACCEPT_LICENSE="* -EVIL"\n'}, "EVIL license(s)"),
        (
            {"LICENSE": "on? ( EVIL ) !on? ( OTHER )", "IUSE": "on", "USE": "on"},
            {"make.conf": 'ACCEPT_LICENSE="* -EVIL -OTHER"\n'},
            "EVIL license(s)",
        ),
        ({}, {"package.mask": "dev-libs/a\n"}, "package.mask"),
    ],
)
def test_a_masked_installed_package_is_named(
    tmp_path, emerge_binary, world_atom, metadata, config, reason
):
    world = _masked_installed(tmp_path, emerge_binary, world_atom, metadata, config)
    run = world.run("-uD", "@world")
    assert run.returncode == 0
    assert f"{INSTALLED}- dev-libs/a-1::test (masked by: {reason})\n" in run.stderr


def test_keywords_do_not_mask_an_installed_package(tmp_path, emerge_binary):
    world = _masked_installed(
        tmp_path, emerge_binary, "dev-libs/p", {"KEYWORDS": "-*"}, {}
    )
    assert INSTALLED not in world.run("-uD", "@world").stderr


@pytest.mark.parametrize(
    "metadata, config, reason",
    [
        ({"RESTRICT": "bindist mirror"}, "* -bindist", "bindist in RESTRICT"),
        ({"PROPERTIES": "interactive"}, "* -interactive", "interactive properties"),
        ({"LICENSE": "|| GPL-2"}, "*", "invalid: LICENSE: expected: '(', got: 'GPL-2'"),
        ({"RESTRICT": "( x"}, "*", "invalid: RESTRICT: Missing ')' at end of string"),
    ],
)
def test_the_mask_reason_says_what_is_refused(
    tmp_path, emerge_binary, metadata, config, reason
):
    accept = f'ACCEPT_RESTRICT="{config}"\nACCEPT_PROPERTIES="{config}"\n'
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-1": metadata},
        config={"make.conf": accept},
    )
    run = world.run("dev-libs/a")
    assert run.returncode == 1
    assert f"- dev-libs/a-1::test (masked by: {reason}" in run.stdout + run.stderr


def test_the_license_of_a_binary_follows_its_own_use(tmp_path, emerge_binary):
    licensed = {"IUSE": "on", "LICENSE": "on? ( EVIL )"}
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={},
        binaries={"dev-libs/a-1": licensed | {"USE": "on"}, "dev-libs/a-2": licensed},
        config={"make.conf": 'ACCEPT_LICENSE="* -EVIL"\n'},
    )
    run = world.run("--usepkgonly", "=dev-libs/a-1")
    assert run.returncode == 1
    assert "EVIL license(s)" in run.stdout + run.stderr
    assert world.run("--usepkgonly", "=dev-libs/a-2").returncode == 0


@pytest.mark.parametrize("solver", SOLVERS)
@pytest.mark.parametrize(
    "target, origin, fixable",
    [("@world", "selected", True), ("dev-libs/a", "args", False)],
)
def test_a_provided_package_names_who_asked_for_it(
    tmp_path, emerge_binary, solver, target, origin, fixable
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-1": {}},
        config={"profile/package.provided": "dev-libs/a-1\n"},
        world=["dev-libs/a"],
    )
    run = world.run(f"--solver={solver}", target)
    assert run.returncode == 0
    assert f"  dev-libs/a pulled in by '{origin}'\n" in run.stderr
    assert ("Remove offending entries from package.provided" in run.stderr) is fixable


@pytest.mark.parametrize("solver", SOLVERS)
@pytest.mark.parametrize(
    "depend, merged",
    [
        ("dev-libs/a dev-libs/b", ["dev-libs/b-1", "dev-libs/p-1"]),
        ("|| ( dev-libs/b dev-libs/a )", ["dev-libs/p-1"]),
        ("|| ( ( dev-libs/a dev-libs/b ) dev-libs/c )", ["dev-libs/b-1", "dev-libs/p-1"]),
        ("on? ( >=dev-libs/a-1 )", ["dev-libs/p-1"]),
        (">=dev-libs/a-2", ["dev-libs/a-2", "dev-libs/p-1"]),
    ],
)
def test_a_provided_dependency_is_not_merged(
    tmp_path, emerge_binary, solver, depend, merged
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/a-1": {},
            "dev-libs/a-2": {},
            "dev-libs/b-1": {},
            "dev-libs/c-1": {},
            "dev-libs/p-1": {"IUSE": "+on", "RDEPEND": depend},
        },
        config={"profile/package.provided": "dev-libs/a-1\n"},
    )
    run = world.run(f"--solver={solver}", "dev-libs/p")
    assert run.returncode == 0
    assert world.rows(run) == [f"[ebuild] {cpv}" for cpv in merged]
