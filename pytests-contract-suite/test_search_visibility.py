"""`--search` judges masks as a merge would.

A package is masked when no version of it may be merged under this
configuration, whatever the architecture; the version shown is one that may.
"""

import pytest
from playground_support import Playground

EBUILDS = {
    "dev-libs/plain-1": {},
    "dev-libs/testing-1": {"KEYWORDS": "~amd64"},
    "dev-libs/accepted-1": {"KEYWORDS": "~amd64"},
    "dev-libs/pmasked-1": {},
    "dev-libs/eula-1": {"LICENSE": "EULA"},
    "dev-libs/two-1": {},
    "dev-libs/two-2": {"KEYWORDS": "~amd64"},
    "app-misc/plain-1": {},
}
CONFIG = {
    "package.accept_keywords": "dev-libs/accepted ~amd64",
    "package.mask": "dev-libs/pmasked",
    "make.conf": 'ACCEPT_LICENSE="* -EULA"\n',
}


@pytest.fixture(name="world")
def _world(tmp_path, emerge_binary):
    return Playground(tmp_path, emerge_binary, ebuilds=EBUILDS, config=CONFIG)


def _hits(run):
    assert run.returncode == 0, run.out
    return [line[3:] for line in run.stdout.splitlines() if line.startswith("*  ")]


def test_masks_follow_the_configuration(world):
    run = world.run("--search", "dev-libs/", pretend=False)
    assert _hits(run) == [
        "dev-libs/accepted",
        "dev-libs/eula [ Masked ]",
        "dev-libs/plain",
        "dev-libs/pmasked [ Masked ]",
        "dev-libs/testing [ Masked ]",
        "dev-libs/two",
    ]


def test_the_available_version_is_one_that_can_be_merged(world):
    run = world.run("--search", "two", pretend=False)
    assert "Latest version available: 1\n" in run.stdout


def test_another_architecture_is_not_amd64(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/arm-1": {"KEYWORDS": "arm64"}, "dev-libs/pc-1": {}},
        profile={"make.defaults": 'ARCH="arm64"\nACCEPT_KEYWORDS="arm64"'},
    )
    run = world.run("--search", "dev-libs/", pretend=False)
    assert _hits(run) == ["dev-libs/arm", "dev-libs/pc [ Masked ]"]


@pytest.mark.parametrize(
    "term,expected",
    [
        ("plain", ["app-misc/plain", "dev-libs/plain"]),
        ("@misc/", ["app-misc/plain"]),
        ("@misc", ["app-misc/plain"]),
        ("%^plain$", ["app-misc/plain", "dev-libs/plain"]),
        ("%@^dev.*/plain$", ["dev-libs/plain"]),
    ],
)
def test_a_term_can_name_the_category(world, term, expected):
    run = world.run("--search", term, "--fuzzy-search=n", "--quiet", pretend=False)
    assert _hits(run) == expected


def test_an_ambiguous_name_shows_the_same_masks(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"app-misc/foo-1": {}, "dev-libs/foo-1": {}},
        config={"package.mask": "dev-libs/foo"},
    )
    run = world.run("foo")
    assert run.returncode == 1
    assert "*  dev-libs/foo [ Masked ]" in run.stdout
