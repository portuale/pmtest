"""Charter property 1: when consumers hold two installed slots of one provider back, the plan
names both slots with their consumers. The expected output follows from the property, not from
Portage."""

import pytest

from playground_support import Playground, both_solvers

_EBUILDS = {
    "dev-libs/p1495prov-1.0": {"SLOT": "1"},
    "dev-libs/p1495prov-1.1": {"SLOT": "1"},
    "dev-libs/p1495prov-2.0": {"SLOT": "2"},
    "dev-libs/p1495prov-2.1": {"SLOT": "2"},
    "dev-libs/p1495one-1": {"RDEPEND": "=dev-libs/p1495prov-1.0"},
    "dev-libs/p1495two-1": {"RDEPEND": "=dev-libs/p1495prov-2.0"},
}
_NOTES = (
    "\n  not merged: 1.1 (dev-libs/p1495one-1 needs =dev-libs/p1495prov-1.0)\n",
    "\n  not merged: 2.1 (dev-libs/p1495two-1 needs =dev-libs/p1495prov-2.0)\n",
)


def _run(tmp_path, emerge_binary, wants, *args):
    """`wants` are @world packages whose newer version needs the newer provider slots."""
    ebuilds = dict(_EBUILDS)
    installed = {
        cpv: _EBUILDS[cpv]
        for cpv in ("dev-libs/p1495prov-1.0", "dev-libs/p1495prov-2.0",
                    "dev-libs/p1495one-1", "dev-libs/p1495two-1")
    }
    world = ["dev-libs/p1495one", "dev-libs/p1495two"]
    for name, atom in wants.items():
        ebuilds[f"dev-libs/{name}-1"] = {}
        ebuilds[f"dev-libs/{name}-2"] = {"RDEPEND": atom}
        installed[f"dev-libs/{name}-1"] = {}
        world.append(f"dev-libs/{name}")
    playground = Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds, installed=installed, world=world)
    run = playground.run("--getbinpkg=n", *args, "@world")
    assert run.returncode == 0, run.out
    return run


@both_solvers
@pytest.mark.parametrize(
    "wants",
    [{}, {"p1495a": ">=dev-libs/p1495prov-1.1:1"}],
    ids=["deep-walk", "one-slot-missed-dependency"],
)
def test_1495_both_held_slots_are_named(emerge_binary, tmp_path, solver, wants):
    run = _run(tmp_path, emerge_binary, wants, *solver, "--update", "--deep")
    # A slot is named by one of: its note, the conflict warning, or the lines of
    # the missed update that needs it.
    for note, slot in zip(_NOTES, (1, 2)):
        block = (f"  dev-libs/p1495prov-{slot}.1 (ebuild)\n    needs: =dev-libs/p1495prov-{slot}.0\n"
                 f"    by:    dev-libs/p1495{('one', 'two')[slot - 1]}-1 (installed)\n")
        row = (f"  it needs >=dev-libs/p1495prov-{slot}.1:{slot}, and dev-libs/p1495"
               f"{('one', 'two')[slot - 1]}-1 needs =dev-libs/p1495prov-{slot}.0\n")
        assert sum(run.out.count(text) for text in (note, block, row)) == 1, run.out
