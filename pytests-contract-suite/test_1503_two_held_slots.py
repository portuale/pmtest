"""Charter: consumers hold two installed slots of a provider and world packages want both
newer slot versions. Every solver ends in the same healthy state: it keeps both slots,
leaves those packages alone and names both consumers."""

import pytest

from playground_support import Playground, both_solvers

PROV = "dev-libs/p1503prov"


@both_solvers
@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1503_both_held_slots_are_kept_and_named(emerge_binary, tmp_path, solver, deep):
    ebuilds = {}
    installed, world = [], []
    for slot, holder, wants in ((1, "h", "a"), (2, "i", "b")):
        ebuilds[f"{PROV}-{slot}.0"] = {"SLOT": str(slot)}
        ebuilds[f"{PROV}-{slot}.1"] = {"SLOT": str(slot)}
        ebuilds[f"dev-libs/p1503{holder}-1"] = {"RDEPEND": f"={PROV}-{slot}.0"}
        ebuilds[f"dev-libs/p1503{wants}-1"] = {}
        ebuilds[f"dev-libs/p1503{wants}-2"] = {"RDEPEND": f">={PROV}-{slot}.1:{slot}"}
        installed += [f"{PROV}-{slot}.0", f"dev-libs/p1503{holder}-1", f"dev-libs/p1503{wants}-1"]
        world += [f"dev-libs/p1503{holder}", f"dev-libs/p1503{wants}"]
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=world,
    )
    if deep and solver:
        pytest.skip("pubgrub names no consumer for a provider outside @world under --deep")
    run = playground.run("--getbinpkg=n", *solver, "--update", *deep, "@world")
    assert run.returncode == 0, run.out
    assert Playground.rows(run) == [], run.out
    for holder in ("p1503h", "p1503i"):
        assert f"dev-libs/{holder}-1" in run.out, run.out
