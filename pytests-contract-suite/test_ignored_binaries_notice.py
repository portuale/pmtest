"""A build from source says why the binary package of that version was not used.

The user asked for binaries: without the reason they cannot tell a missing
package from one they could have used.
"""

import pytest
from playground_support import Playground

NOTICE = "!!! The following binary packages have been ignored due to"
SOLVERS = ["portage", "pubgrub"]


def _use(tmp_path, emerge_binary, **changes):
    options = {
        "ebuilds": {"dev-libs/a-1": {"IUSE": "foo bar"}, "dev-libs/b-1": {}},
        "binaries": {"dev-libs/a-1": {"IUSE": "foo bar", "USE": "foo"}},
    } | changes
    return Playground(tmp_path, emerge_binary, **options)


def _deps(tmp_path, emerge_binary):
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-1": {"RDEPEND": "dev-libs/b"}, "dev-libs/b-1": {}},
        binaries={"dev-libs/a-1": {}},
    )


@pytest.mark.parametrize("solver", SOLVERS)
def test_other_use_flags_are_named(tmp_path, emerge_binary, solver):
    world = _use(tmp_path, emerge_binary)
    run = world.run("--usepkg", f"--solver={solver}", "dev-libs/a")
    assert run.returncode == 0
    assert world.rows(run) == ["[ebuild] dev-libs/a-1"]
    assert f"{NOTICE} non matching USE:\n\n    =dev-libs/a-1 foo\n" in run.stderr
    assert "--binpkg-respect-use=n" in run.stderr


@pytest.mark.parametrize("solver", SOLVERS)
def test_changed_dependencies_are_named(tmp_path, emerge_binary, solver):
    world = _deps(tmp_path, emerge_binary)
    run = world.run("--usepkg", f"--solver={solver}", "dev-libs/a")
    assert "[ebuild] dev-libs/a-1" in world.rows(run)
    assert (
        f"{NOTICE} changed dependencies:\n\n    dev-libs/a-1::test\n" in run.stderr
    )
    assert "--binpkg-changed-deps=n" in run.stderr


@pytest.mark.parametrize(
    "options",
    [
        ["--usepkg", "--quiet"],
        ["--usepkg", "--binpkg-respect-use=y"],
        ["--usepkg", "--binpkg-respect-use=n"],
        ["--usepkg", "--usepkg-exclude=dev-libs/a"],
        [],
    ],
)
def test_who_knows_already_is_not_told(tmp_path, emerge_binary, options):
    world = _use(tmp_path, emerge_binary)
    run = world.run(*options, "dev-libs/a")
    assert run.returncode == 0
    assert NOTICE not in run.out


def test_only_packages_that_are_built_are_listed(tmp_path, emerge_binary):
    world = _use(
        tmp_path,
        emerge_binary,
        installed={"dev-libs/a-1": {"IUSE": "foo bar"}},
    )
    assert NOTICE not in world.run("--usepkg", "dev-libs/b").out


def test_a_binary_whose_ebuild_is_gone_says_so(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-1": {}, "dev-libs/a-2": {}},
        binaries={"dev-libs/a-2": {}, "dev-libs/a-3": {}},
        config={"package.mask": "=dev-libs/a-2"},
    )
    options = ("--usepkgonly", "--use-ebuild-visibility=y")
    run = world.run(*options, "=dev-libs/a-3")
    assert run.returncode == 1
    assert "dev-libs/a-3::test (masked by: ebuild not available)" in run.stderr
    assert world.run("--usepkgonly", "=dev-libs/a-3").returncode == 0
