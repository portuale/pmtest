"""Backlog #1204: a blocker named by two dependency keys is shown once.

`DEPEND="${RDEPEND}"` is a common ebuild idiom, so a blocker in `RDEPEND` is
usually named twice. It is one block of one package: one `[blocks` row
(found by an fs-test run, where `glib` printed its blocker twice).
"""

import subprocess

import pytest



@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_blocker_named_by_two_dependency_keys_is_one_row(emerge_binary, fixture_env, solver):
    """The fixture names `!!dev-libs/samepkg` in `RDEPEND` and `DEPEND`; the
    block cannot be solved here, so the run fails."""
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "dev-libs/dupblockerpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    blocks = [line for line in run.stdout.splitlines() if line.startswith("[blocks")]
    assert len(blocks) == 1, out
    assert "dev-libs/dupblockerpkg-1.0" in blocks[0], out
