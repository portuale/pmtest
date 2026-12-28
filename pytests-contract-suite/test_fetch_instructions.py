"""The merge list tells what must be downloaded by hand.

A package with `RESTRICT=fetch` stops the run half way when its files are
missing. PMS: `pkg_nofetch` prints what to do. Charter property 5: the user
learns it from the preview, not from the failure.
"""

import os

import pytest
from playground_support import Playground

URI = "http://127.0.0.1:1/f.tar"
EBUILDS = {
    "dev-libs/f-1": {
        "RESTRICT": "fetch",
        "SRC_URI": URI,
        "functions": 'pkg_nofetch() { einfo "get ${A} from the vendor"; }',
    },
    "dev-libs/p-1": {"RDEPEND": "dev-libs/f"},
    "dev-libs/free-1": {"SRC_URI": URI},
}
SAYS = "get f.tar from the vendor"


@pytest.fixture
def world(tmp_path, emerge_binary):
    return Playground(tmp_path, emerge_binary, ebuilds=EBUILDS)


@pytest.mark.parametrize("options", [[], ["-v"], ["-q"], ["--tree"], ["-q", "--columns"]])
def test_the_preview_prints_the_instructions(world, options):
    run = world.run(*options, "dev-libs/p")
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert run.stdout.count("Fetch instructions for dev-libs/f-1:") == 1, out
    assert out.count(SAYS) == 1, out


def test_no_build_directory_is_left(world, tmp_path):
    before = {str(p) for p in tmp_path.rglob("*")}
    world.run("dev-libs/f")
    left = {str(p) for p in tmp_path.rglob("*")} - before
    assert not [p for p in left if os.sep + "portage" + os.sep in p and "temp" in p], left


@pytest.mark.parametrize("args", [["dev-libs/free"], ["--onlydeps", "dev-libs/f"]])
def test_nothing_is_printed_when_nothing_is_needed(world, args):
    run = world.run(*args)
    assert run.returncode == 0, run.stderr
    assert "Fetch instructions" not in run.stdout


def test_the_short_columns_have_no_brackets(tmp_path, emerge_binary):
    """`-q --columns` is the form scripts read (emerge(1), `--columns`)."""
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/a-1": {"IUSE": "x"},
            "dev-libs/a-2": {"IUSE": "x"},
            "dev-libs/b-1": {},
            "dev-libs/c-1": {"RDEPEND": "!!dev-libs/b"},
        },
        installed={"dev-libs/a-1": {}},
    )
    run = world.run("-q", "--columns", "-u", "dev-libs/a", "dev-libs/b")
    rows = [line.split(" to ")[0] for line in run.stdout.splitlines() if "dev-libs/" in line]
    assert rows == ["    U  dev-libs/a 2 [1]", " N     dev-libs/b 1"], run.stdout
    run = world.run("-q", "--columns", "dev-libs/b", "dev-libs/c")
    assert 'B      dev-libs/b ("dev-libs/b" is hard blocking dev-libs/c-1)' in run.stdout
