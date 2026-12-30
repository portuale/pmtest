"""Charter property 5: the holder lines under a skipped update describe the version that was
skipped, not a newer one of the same slot."""

import pytest

from playground_support import Playground


def _run(tmp_path, emerge_binary, *args):
    ebuilds = {
        "dev-libs/p1517p-1.0": {"SLOT": "1"},
        "dev-libs/p1517p-1.1": {"SLOT": "1"},
        "dev-libs/p1517q-1.0": {},
        "dev-libs/p1517q-1.1": {},
        "dev-libs/p1517h-1": {"RDEPEND": "=dev-libs/p1517p-1.0"},
        "dev-libs/p1517k-1": {"RDEPEND": "=dev-libs/p1517q-1.0"},
        "dev-libs/p1517a-1": {},
        "dev-libs/p1517a-2": {"RDEPEND": ">=dev-libs/p1517p-1.1:1"},
        "dev-libs/p1517a-3": {"RDEPEND": ">=dev-libs/p1517q-1.1"},
    }
    installed = (
        "dev-libs/p1517p-1.0",
        "dev-libs/p1517q-1.0",
        "dev-libs/p1517h-1",
        "dev-libs/p1517k-1",
        "dev-libs/p1517a-1",
    )
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=["dev-libs/p1517h", "dev-libs/p1517k", "dev-libs/p1517a"],
    )
    run = playground.run("--getbinpkg=n", *args)
    assert run.returncode == 0, run.out
    return run


@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1517_the_holder_lines_are_those_of_the_skipped_version(emerge_binary, tmp_path, deep):
    run = _run(tmp_path, emerge_binary, "--update", *deep, "<dev-libs/p1517a-3")
    assert "it needs >=dev-libs/p1517p-1.1:1, and dev-libs/p1517h-1" in run.out, run.out
    assert "p1517q" not in run.out, run.out
