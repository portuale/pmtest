"""Removing a package leaves alone what another installed package records.

Expected behaviour from the charter (removal must not damage what stays
installed): a path two packages record belongs to both, a directory included,
and a removal stops when it cannot read who owns what.
"""

import os
import subprocess

import pytest

from small_world_support import SmallWorld


@pytest.fixture
def world(emerge_binary, tmp_path):
    w = SmallWorld(tmp_path, emerge_binary, [{"cpv": "app-misc/a-1"}])
    for cpv in ("app-misc/a-1", "dev-libs/b-1"):
        w.install(cpv)
        own = f"/usr/share/{cpv.split('/')[1]}"
        (w.root / own.lstrip("/")).mkdir(parents=True)
        (w.root / "usr/share/both").mkdir(exist_ok=True)
        (w.root / "var/db/pkg" / cpv / "CONTENTS").write_text(
            f"dir /usr\ndir /usr/share\ndir /usr/share/both\ndir {own}\n"
        )
    return w


def _remove(world, atom):
    return subprocess.run(
        [world.emerge, "--ignore-default-opts", "-C", atom],
        capture_output=True,
        text=True,
        check=False,
        env=dict(world.env, CLEAN_DELAY="0", EMERGE_WARNING_DELAY="0"),
        timeout=60,
    )


def test_an_empty_directory_of_two_packages_goes_with_the_last_one(world):
    share = world.root / "usr/share"
    run = _remove(world, "app-misc/a")
    assert run.returncode == 0, run.stdout + run.stderr
    assert not (share / "a-1").exists()
    assert (share / "both").is_dir()
    run = _remove(world, "dev-libs/b")
    assert run.returncode == 0, run.stdout + run.stderr
    assert not (share / "both").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="permissions do not stop root")
def test_nothing_is_removed_when_a_category_cannot_be_listed(world):
    shared = world.root / "usr/share/both/file"
    shared.write_text("x\n")
    stat = f"9dd4e461268c8034f5c8564e155c67a6 {int(shared.stat().st_mtime)}"
    for cpv in ("app-misc/a-1", "dev-libs/b-1"):
        with (world.root / "var/db/pkg" / cpv / "CONTENTS").open("a") as contents:
            contents.write(f"obj /usr/share/both/file {stat}\n")
    category = world.root / "var/db/pkg/dev-libs"
    category.chmod(0)
    try:
        run = _remove(world, "app-misc/a")
    finally:
        category.chmod(0o755)
    assert run.returncode != 0, run.stdout + run.stderr
    assert shared.exists()
    assert (world.root / "var/db/pkg/app-misc/a-1").is_dir()
