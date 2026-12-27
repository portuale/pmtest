"""`--deselect 'cat/*'` drops the world entries the wildcard matches."""

import pytest
from playground_support import Playground

WORLD = ["app-misc/other", "dev-libs/a", "dev-libs/b:2"]


@pytest.mark.parametrize(
    "target,left",
    [
        ("dev-libs/*", ["app-misc/other"]),
        ("*/*", []),
        ("*/a", ["app-misc/other", "dev-libs/b:2"]),
        # As with a plain `cat/pkg:slot`, an entry without a slot is matched too.
        ("dev-libs/*:2", ["app-misc/other"]),
        ("dev-libs/*:3", ["app-misc/other", "dev-libs/b:2"]),
        ("sys-apps/*", WORLD),
    ],
)
def test_a_wildcard_names_world_entries(tmp_path, emerge_binary, target, left):
    world = Playground(tmp_path, emerge_binary, ebuilds={}, world=WORLD)
    run = world.run("--deselect", target, pretend=False)
    assert run.returncode == 0, run.out
    assert (world.root / "var/lib/portage/world").read_text().split() == left


def test_a_malformed_target_is_still_refused(tmp_path, emerge_binary):
    world = Playground(tmp_path, emerge_binary, ebuilds={}, world=WORLD)
    run = world.run("--deselect", "dev-libs/a b*", pretend=False)
    assert run.returncode == 1
    assert "invalid atom" in run.stderr
