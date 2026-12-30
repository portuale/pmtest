"""Charter property 5: when a plan upgrades two slots of a provider that abandoned packages pin,
each of those packages is paired with the version that replaces its own slot."""

import re

import pytest

from playground_support import Playground, both_solvers

PROV = "dev-libs/p1513prov"


@both_solvers
@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1513_the_unmet_note_stays_within_a_slot(emerge_binary, tmp_path, solver, deep):
    ebuilds = {}
    installed, world = [], []
    for slot, holder, wants in ((1, "h", "a"), (2, "i", "b")):
        ebuilds[f"{PROV}-{slot}.0"] = {"SLOT": str(slot)}
        ebuilds[f"{PROV}-{slot}.1"] = {"SLOT": str(slot)}
        ebuilds[f"dev-libs/p1513{holder}-1"] = {"RDEPEND": f"={PROV}-{slot}.0"}
        ebuilds[f"dev-libs/p1513{wants}-1"] = {}
        ebuilds[f"dev-libs/p1513{wants}-2"] = {"RDEPEND": f">={PROV}-{slot}.1:{slot}"}
        installed += [f"{PROV}-{slot}.0", f"dev-libs/p1513{holder}-1", f"dev-libs/p1513{wants}-1"]
        world.append(f"dev-libs/p1513{wants}")
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=world,
    )
    run = playground.run("--getbinpkg=n", *solver, "--update", *deep, "@world")
    assert run.returncode == 0, run.out
    assert re.findall(r"^  (dev-libs/\S+): its dependency (\S+) is not satisfied by (\S+)$",
                      run.out, re.M) == [
        ("dev-libs/p1513h-1", f"={PROV}-1.0", f"{PROV}-1.1"),
        ("dev-libs/p1513i-1", f"={PROV}-2.0", f"{PROV}-2.1"),
    ], run.out
