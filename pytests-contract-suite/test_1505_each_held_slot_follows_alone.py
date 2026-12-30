"""Charter property 1: consumers of two installed slots of one provider are judged per slot.
The consumer of one slot has a version that follows and the other has none: that slot is
upgraded with its consumer, the other stays and only its own consumer holds it."""

import pytest

from playground_support import Playground, both_solvers

PROV = "dev-libs/p1505prov"


@both_solvers
@pytest.mark.parametrize("follows", [1, 2], ids=["slot-1-follows", "slot-2-follows"])
def test_1505_one_slot_follows_while_the_other_is_held(emerge_binary, tmp_path, solver, follows):
    stuck = 3 - follows
    consumer = {1: "dev-libs/p1505one", 2: "dev-libs/p1505two"}
    ebuilds = {}
    for slot in (1, 2):
        ebuilds[f"{PROV}-{slot}.0"] = {"SLOT": str(slot)}
        ebuilds[f"{PROV}-{slot}.1"] = {"SLOT": str(slot)}
        ebuilds[f"{consumer[slot]}-1"] = {"RDEPEND": f"={PROV}-{slot}.0"}
    ebuilds[f"{consumer[follows]}-2"] = {"RDEPEND": f"={PROV}-{follows}.1"}
    installed = [f"{PROV}-1.0", f"{PROV}-2.0", f"{consumer[1]}-1", f"{consumer[2]}-1"]
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=[consumer[1], consumer[2]],
    )
    run = playground.run(
        "--getbinpkg=n", *solver, "--update", "--oneshot", f"{PROV}:1", f"{PROV}:2")
    assert run.returncode == 0, run.out
    assert set(Playground.rows(run)) == {
        f"[ebuild] {consumer[follows]}-2",
        f"[ebuild] {PROV}-{follows}.1",
    }, run.out
    assert f"{consumer[stuck]}-1" in run.out, run.out
    assert f"by:    {consumer[follows]}-1" not in run.out, run.out
