"""`mrg --plan-world[=update|emptytree]` on the fixture world. Expected behaviour comes from the
charter, not from Portage (`--plan-world` does not exist there): property 5 (a message names what
it did and what it did not do), property 1 (the JSON plan is one the health checker can judge),
and the PMS (`dependencies.tex`: everything is built, so every build-time edge binds)."""

import json
import re
import shutil
import subprocess

import health_checker as hc
import pytest
from conftest import fixtures_copytree_ignore, seed_updates_record


def _plan(mrg_binary, fixture_env, *args):
    return subprocess.run(
        [str(mrg_binary), "--plan-world", *args],
        capture_output=True, text=True, env=fixture_env, check=False,
    )


def test_plan_world_update_says_on_stderr_what_it_did_not_check(mrg_binary, fixture_env):
    """Charter property 5: two stderr lines, the count and the order, then what was not looked
    at and the command that does look; stdout is the rows and nothing else."""
    run = _plan(mrg_binary, fixture_env, "--sort", "depend")
    assert run.returncode == 0, run.stderr
    assert run.stderr == (
        "plan-world: 4 to install (4 builds including 0 bootstrap), order depend\n"
        "not checked: REQUIRED_USE, slot conflicts, USE rebuilds; "
        "run 'mrg -puDN @world' for the full plan\n"
    )
    assert run.stdout.splitlines() == [
        "[ebuild  N     ] dev-libs/innernestedsetpkg-1.0:0",
        "[ebuild  N     ] dev-libs/newpkg-1.0:0",
        "[ebuild     U  ] dev-libs/upgradepkg-2.0:0 [1.0]",
        "[ebuild  N     ] dev-libs/withdeps-1.0:0",
    ]


def test_plan_world_with_the_mode_named_is_the_bare_plan(mrg_binary, fixture_env):
    """Owner decision Q1 of plan 02.692: a bare `--plan-world` is `--plan-world=update`."""
    bare = _plan(mrg_binary, fixture_env, "--sort", "depend")
    named = subprocess.run(
        [str(mrg_binary), "--plan-world=update", "--sort", "depend"],
        capture_output=True, text=True, env=fixture_env, check=False,
    )
    assert (named.returncode, named.stdout, named.stderr) == (0, bare.stdout, bare.stderr)


def test_plan_world_emptytree_lists_every_reached_slot_and_names_its_full_plan(mrg_binary, fixture_env):
    """Charter property 5 and the PMS: everything is built, so a kept version is an `R` row, and
    the stderr line names `mrg -pe @world`, with no USE rebuilds left to mention."""
    run = subprocess.run(
        [str(mrg_binary), "--plan-world=emptytree", "--sort", "depend"],
        capture_output=True, text=True, env=fixture_env, check=False,
    )
    assert run.returncode == 0, run.stderr
    rows = run.stdout.splitlines()
    assert "[ebuild   R    ] dev-libs/systempkg-1.0:0" in rows
    assert "[ebuild     U  ] dev-libs/upgradepkg-2.0:0 [1.0]" in rows
    assert all(r.startswith("[ebuild") for r in rows)
    assert run.stderr == (
        f"plan-world: {len(rows)} to install ({len(rows)} builds including 0 bootstrap), order depend\n"
        "not checked: REQUIRED_USE, slot conflicts; "
        "run 'mrg -pe @world' for the full plan\n"
    )


def test_plan_world_unknown_mode_is_a_usage_error_naming_both(mrg_binary, fixture_env):
    """Charter property 5: the message names the two modes that exist."""
    run = subprocess.run([str(mrg_binary), "--plan-world=full"],
                         capture_output=True, text=True, env=fixture_env, check=False)
    assert (run.returncode, run.stdout) == (2, "")
    assert "update" in run.stderr and "emptytree" in run.stderr, run.stderr


def test_plan_world_emptytree_json_is_a_plan_the_checker_loads(mrg_binary, fixture_env):
    """Charter property 1: a kept version is a `reinstall` entry, is not repeated in `kept`, and
    the checker finds nothing wrong that the installed system did not have already."""
    run = subprocess.run(
        [str(mrg_binary), "--plan-world=emptytree", "--json", "--sort", "depend"],
        capture_output=True, text=True, env=fixture_env, check=False)
    doc = hc.parse_json_output(run.stdout)
    assert run.returncode == 0 and doc is not None, run.stdout + run.stderr
    assert len(run.stdout.splitlines()) == 1
    by_package = {e["package"]: e["outcome"] for e in doc["entries"]}
    assert by_package["systempkg"] == "reinstall" and by_package["upgradepkg"] == "upgrade"
    assert "systempkg" not in {k["package"] for k in doc["kept"]}
    assert [e["merge_order"] for e in doc["entries"]] == list(range(len(doc["entries"])))
    vdb = hc.Path(fixture_env["ROOT"]) / "var/db/pkg"
    found = [f for f in hc.check_document(doc, vdb) if f.is_failure and not f.pre_existing]
    assert found == [], found


def test_740_the_plan_takes_the_newest_arm(mrg_binary, fixture_env, tmp_path):
    """Charter property 3 (backlog #740): the fast plan takes the `||` arm whose atoms the
    best visible candidates match, so the compat package is new and the provider upgrades
    instead of staying pinned to the installed sub-slot. A CASES/`emerge` pin is the wrong
    shape: this is the fast plan, not `emerge`."""
    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("dev-libs/w740user\ndev-libs/w740sudo\n")
    for pf, slot in (("dev-libs/w740prov-3", "0/3"), ("dev-libs/w740sudo-1", "0")):
        vdb = root / "var/db/pkg" / pf
        vdb.mkdir(parents=True)
        (vdb / "CATEGORY").write_text("dev-libs\n")
        (vdb / "SLOT").write_text(f"{slot}\n")
        (vdb / "EAPI").write_text("8\n")
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    run = subprocess.run(
        [str(mrg_binary), "--plan-world"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "[ebuild  N     ] dev-libs/w740compat-3:3" in run.stdout.splitlines(), run.stdout
    assert "[ebuild     U  ] dev-libs/w740prov-4:0 [3]" in run.stdout.splitlines(), run.stdout


# --- backlog #766: the fast plan and the resolver judge stale slot-operator bindings ---------------
#
# Two implementations of one PMS rule (`sec:slot-dep`: a `:=` dependency recorded on `prov:0/5.42`
# breaks when the plan leaves `prov` on another sub-slot), over two data models. Decision (owner,
# 2026-11-16, plan `LLM/02.766-stale-rule-one-place.opus.md`): keep both and pin their agreement
# here. Comparison key: the consumer `cat/pkg`. Atom and provider are compared per consumer and
# reported apart. "Reinstalls" are the `reinstall` rows of installed packages whose VDB entry records
# a slot-operator binding with a sub-slot: the fast plan answers `-uD`, the resolver `-uDN`, so other
# `--newuse` reinstalls are not stale consumers. Agreement pins take their expected sets from how the
# root is built (PMS rule + the #761 ruling); DIFFERENCE pins record current behaviour exactly, with
# the gate class and the residue in the id (plan 02.766, `before/classes.txt`).

_BIND_766 = "dev-libs/p569prov:0/5.42="
_PIN_766 = "=dev-libs/p569prov-5.42* " + _BIND_766
_NEW_766 = "dev-libs/p569prov-5.44"
_PIN_B_838 = "=dev-libs/p838b-1* dev-libs/p838b:0/1="
_OR_1485 = "|| ( =dev-libs/p569prov-5.42* =dev-libs/p838b-1* )"
# Roots: name -> (world atoms added, installed entries added as (cpv, RDEPEND, DEPEND)).
_ROOTS_766 = {
    "ctl": ([], []),
    "prov": (["dev-libs/p569prov"], []),
    "r698": (
        ["dev-libs/p698rebuild", "dev-libs/p698reinst", "dev-libs/p698upg"],
        [("dev-libs/p698rebuild-1", _BIND_766, ""), ("dev-libs/p698reinst-1", _PIN_766, ""),
         ("dev-libs/p698upg-1", _PIN_766, "")],
    ),
    "r703": (
        ["dev-libs/p698rebuild", "dev-libs/p573virt"],
        [("dev-libs/p698rebuild-1", _BIND_766, ""), ("dev-libs/p698reinst-1", _PIN_766, ""),
         ("dev-libs/p698upg-1", _PIN_766, ""), ("dev-libs/p573virt-1", _PIN_766, "")],
    ),
    "bdw": (["dev-libs/p569prov", "dev-libs/p698rebuild"], [("dev-libs/p698rebuild-1", "", _BIND_766)]),
    "pull": (["dev-libs/p569pull"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "gone": (["dev-libs/p569prov"], [("dev-libs/p766gone-1", _BIND_766, "")]),
    # #778: the consumer's only ebuild is package.mask'd, so it cannot be rebuilt either.
    "a2": (["dev-libs/p569prov"], [("dev-libs/hardmaskedpkg-1.0", _BIND_766, "")]),
    "outr": (["dev-libs/p569prov"], [("dev-libs/p698rebuild-1", _BIND_766, "")]),
    "outpin": (["dev-libs/p569prov"], [("dev-libs/p698reinst-1", _PIN_766, "")]),
    "bdout": (["dev-libs/p569prov"], [("dev-libs/p698rebuild-1", "", _BIND_766)]),
    "unred": (
        ["dev-libs/p569prov", "dev-libs/p698rebuild"],
        [("dev-libs/p698rebuild-1", "|| ( " + _BIND_766, "")],
    ),
    "a10": (["dev-libs/p569prov"], [("dev-libs/p573virt-1", _BIND_766, "")]),
    # #823: a10 with the consumer recording its tree's own pin (what a build from the tree records).
    "a10pin": (["dev-libs/p569prov"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    # #808: the consumer's tree accepts the new provider through a `||` arm naming a package the plan
    # does not merge on its own.
    "a808": (["dev-libs/p569prov"], [("dev-libs/p808virt-1", _BIND_766, "")]),
    # #809: the accepting `||` arm names a package that does not exist.
    "a809": (["dev-libs/p569prov"], [("dev-libs/p809virt-1", _BIND_766, "")]),
    # #826: `r698`'s world and holders plus the out-of-walk consumer that cannot follow the provider.
    "a826mix": (
        ["dev-libs/p698rebuild", "dev-libs/p698reinst", "dev-libs/p698upg"],
        [("dev-libs/p698rebuild-1", _BIND_766, ""), ("dev-libs/p698reinst-1", _PIN_766, ""),
         ("dev-libs/p698upg-1", _PIN_766, ""), ("dev-libs/p573virt-1", _PIN_766, "")],
    ),
    # #826: only `p698reinst` is in the world; `p698upg-1` and `p573virt-1` are out of the walk.
    "upgw": (
        ["dev-libs/p698reinst"],
        [("dev-libs/p698reinst-1", _PIN_766, ""), ("dev-libs/p698upg-1", _PIN_766, ""),
         ("dev-libs/p573virt-1", _PIN_766, "")],
    ),
    # #826: a world package whose only version needs the new provider, and the consumer that cannot follow.
    "a826only": (["dev-libs/p826only"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    # #1498: the same, with the world holding a package that needs `p826only`.
    "a826dep": (["dev-libs/p826dep"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    # #1509: a world package whose newer version needs `p826only` and whose older one does not; `a1509i`
    # has the older one installed.
    "a1509": (["dev-libs/p1509dep"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "a1509i": (["dev-libs/p1509dep"],
               [("dev-libs/p573virt-1", _PIN_766, ""), ("dev-libs/p1509dep-1", "", "")]),
    # #1511: the consumer recorded a `:=` on a provider its tree ebuild no longer names.
    "vdrop": (["dev-libs/p569prov", "dev-libs/p838b"],
              [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p573virt-1", "dev-libs/p838b:0/1=", "")]),
    # #1497: `vorstale` with the binding stale before the plan (`p838b` already on sub-slot 2).
    "vorold": (["dev-libs/p569prov", "dev-libs/p838b"],
               [("dev-libs/p838b-2", "", "", "0/2"), ("dev-libs/p1477prov-1", "", ""),
                ("dev-libs/p573virt-1",
                 "|| ( =dev-libs/p569prov-5.42* =dev-libs/p1477prov-1* ) dev-libs/p838b:0/1=", "")]),
    # #838: shapes the hold's required-move test and the scan's one-refusal-per-consumer left open.
    # The blocker `!>=p569prov-5.44` needs the old provider: with the provider in the world the move
    # and the blocker meet, and without the move the consumer is fine.
    "old": (["dev-libs/p569prov", "dev-libs/p838old"], []),
    "oldc": (["dev-libs/p569prov", "dev-libs/p838old"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    # A `flag? ( =p569prov-5.44* )` dependency, the flag on by default.
    "use": (["dev-libs/p838use"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    # One out-of-walk consumer recording a pin on each of two providers; `p569pull-2` needs the first.
    "dual": (["dev-libs/p569pull", "dev-libs/p838b"],
             [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p838dual-1", _PIN_766 + " " + _PIN_B_838, "")]),
    "dualb": (["dev-libs/p838b", "dev-libs/p569prov"],
              [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p838dual-1", _PIN_766 + " " + _PIN_B_838, "")]),
    "duala": (["dev-libs/p569pull"],
              [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p838dual-1", _PIN_766 + " " + _PIN_B_838, "")]),
    # The consumer is in the walk: its recorded binding on the first provider, its pin on the second.
    "a10d": (["dev-libs/p569prov", "dev-libs/p838dual"],
             [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p838dual-1", _BIND_766 + " " + _PIN_B_838, "")]),
    # #774: the only version of the holder that accepts the new provider is keyword-masked.
    "w774": (["dev-libs/p569prov", "dev-libs/p774mask"], [("dev-libs/p774mask-1", _PIN_766, "")]),
    # #775: installed 1 accepts the new provider; the newest visible version, 2, still pins the old one.
    "w775": (["dev-libs/p569prov", "dev-libs/p775pick"], [("dev-libs/p775pick-1", _PIN_766, "")]),
    # #844: a world package whose blocker `!<p569prov-5.44` unmerges the installed provider. The
    # consumer `p573virt-1` is outside the world (`blk`, `b44`), in the world (`blkw`, `b44w`), or
    # kept only through a build-time edge of a world package (`blkb`, `b44b`). `p838blk` has an older
    # version without the blocker; `p844blk` has one version only.
    "blk": (["dev-libs/p838blk"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "b44": (["dev-libs/p844blk"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "blkw": (["dev-libs/p838blk", "dev-libs/p573virt"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "b44w": (["dev-libs/p844blk", "dev-libs/p573virt"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "blkb": (["dev-libs/p838blk", "dev-libs/p844bd"],
             [("dev-libs/p573virt-1", _PIN_766, ""), ("dev-libs/p844bd-1", "", "dev-libs/p573virt")]),
    "b44b": (["dev-libs/p844blk", "dev-libs/p844bd"],
             [("dev-libs/p573virt-1", _PIN_766, ""), ("dev-libs/p844bd-1", "", "dev-libs/p573virt")]),
    # #848: the blocker owner is reached through a `||` (`or848`, `or848r`: first arm `p848blk`, second
    # `p848alt`) or only as a plain dependency of a world package (`dp848`: `p848own-2` blocks and
    # `-1` does not; `dpx848`: the dependent needs `>=p848own-2`). The consumer `p573virt-1` is kept by
    # the world in `or848`, `dp848` and `dpx848`, and outside it in `or848r`.
    "or848": (["dev-libs/p848top", "dev-libs/p573virt"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "or848r": (["dev-libs/p848top"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "dp848": (["dev-libs/p848dep", "dev-libs/p573virt"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "dpx848": (["dev-libs/p848depx", "dev-libs/p573virt"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    "dpr848": (["dev-libs/p848dep"], [("dev-libs/p573virt-1", _PIN_766, "")]),
    # #850: the installed `p850inst-1` records `!>=p850tgt-2`; the world upgrades `p850tgt` (installed -1).
    # `i850`: `p850inst` is in the world (a depclean keeps it); `i850r`: it is not (a depclean removes it).
    "i850": (["dev-libs/p850tgt", "dev-libs/p850inst"],
             [("dev-libs/p850tgt-1", "", ""), ("dev-libs/p850inst-1", "!>=dev-libs/p850tgt-2", "")]),
    "d773": (["dev-libs/p569prov", "dev-libs/p850tgt"],
             [("dev-libs/p850tgt-0", "dev-libs/p573virt", ""), ("dev-libs/p573virt-1", _PIN_766, "")]),
    "i850d": (["dev-libs/p850tgt"],
              [("dev-libs/p850tgt-0", "dev-libs/p850inst", ""), ("dev-libs/p850inst-1", "!>=dev-libs/p850tgt-2", "")]),
    "i850r": (["dev-libs/p850tgt"],
              [("dev-libs/p850tgt-1", "", ""), ("dev-libs/p850inst-1", "!>=dev-libs/p850tgt-2", "")]),
    # #855: the world keeps an installed holder that blocks the only version of a world package.
    "h855": (["dev-libs/p855only", "dev-libs/p855hold"], [("dev-libs/p855hold-1", "!dev-libs/p855only", "")]),
    # #856: the world's `p856own-2` blocks `p856kept`; `k856` the world keeps it, `k856r` a depclean removes it,
    # `k856n` the owner `p856solo` has one version only.
    "k856": (["dev-libs/p856own", "dev-libs/p856kept"],
             [("dev-libs/p856own-1", "", ""), ("dev-libs/p856kept-1", "", "")]),
    "k856r": (["dev-libs/p856own"], [("dev-libs/p856own-1", "", ""), ("dev-libs/p856kept-1", "", "")]),
    "k856n": (["dev-libs/p856solo", "dev-libs/p856kept"], [("dev-libs/p856kept-1", "", "")]),
    # #852: `b44w` plus a second installed consumer of the provider that the world keeps as well.
    "m852": (["dev-libs/p844blk", "dev-libs/p573virt", "dev-libs/p852c"],
             [("dev-libs/p573virt-1", _PIN_766, ""), ("dev-libs/p852c-1", _PIN_766, "")]),
    # #1479: the consumer recorded only its tree's version pin, no `:=` binding.
    "vpin": (["dev-libs/p569prov"], [("dev-libs/p573virt-1", "=dev-libs/p569prov-5.42*", "")]),
    "vpingone": (["dev-libs/p569prov", "dev-libs/p766gone"], [("dev-libs/p766gone-1", "=dev-libs/p569prov-5.42*", "")]),
    # #1483: a world consumer with a `:=` binding and no ebuild left.
    "gonew": (["dev-libs/p569prov", "dev-libs/p766gone"], [("dev-libs/p766gone-1", _BIND_766, "")]),
    # #1483: the same with a version pin on `p569prov` and the binding on a second provider.
    "gonedual": (["dev-libs/p569prov", "dev-libs/p838b", "dev-libs/p766gone"],
                 [("dev-libs/p838b-1", "", "", "0/1"),
                  ("dev-libs/p766gone-1", "=dev-libs/p569prov-5.42* dev-libs/p838b:0/1=", "")]),
    # #1484: the same consumer, with nothing that needs it.
    "vpingoneout": (["dev-libs/p569prov"], [("dev-libs/p766gone-1", "=dev-libs/p569prov-5.42*", "")]),
    # #1477: the consumer accepts the intermediate provider 2, not the newest 3. `i1477w` also
    # has the provider in the world.
    "i1477": (["dev-libs/p1477user"],
              [("dev-libs/p1477prov-1", "", ""), ("dev-libs/p1477user-1", "<dev-libs/p1477prov-3", "")]),
    "i1477w": (["dev-libs/p1477prov", "dev-libs/p1477user"],
               [("dev-libs/p1477prov-1", "", ""), ("dev-libs/p1477user-1", "<dev-libs/p1477prov-3", "")]),
    # #1492: the provider has a revision bump inside the bound sub-slot and a newer sub-slot.
    "i1492": (["dev-libs/p1492user"],
              [("dev-libs/p1492prov-1", "", "", "0/1"),
               ("dev-libs/p1492user-1", "dev-libs/p1492prov:0/1=", "")]),
    # #1485: the consumer recorded a `||`; its second branch is still met after the provider moves.
    # `vor`: the tree of `p573virt` needs the old provider. `vorw`: the tree of `p698rebuild` accepts any.
    "vor": (["dev-libs/p569prov"],
            [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p573virt-1", _OR_1485, "")]),
    "vorw": (["dev-libs/p569prov", "dev-libs/p698rebuild"],
             [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p698rebuild-1", _OR_1485, "")]),
    # #1497: the same `||` beside a `:=` binding the plan makes stale; `p1477prov-1` meets the `||`.
    "vorstale": (["dev-libs/p569prov", "dev-libs/p838b"],
                 [("dev-libs/p838b-1", "", "", "0/1"), ("dev-libs/p1477prov-1", "", ""),
                  ("dev-libs/p573virt-1",
                   "|| ( =dev-libs/p569prov-5.42* =dev-libs/p1477prov-1* ) dev-libs/p838b:0/1=", "")]),
}


_KEPT_CONSUMERS = ("dev-libs/p573virt", "dev-libs/p809virt", "dev-libs/p838dual")


def _root_766(fixture_env, tmp_path, name, kept=False):
    """A scratch ROOT mirroring `_698_root`: the shared vdb plus installed consumers that recorded
    a binding on the provider's old sub-slot; the updates record is seeded so `--pretend` applies
    no global update to it."""
    world, installed = _ROOTS_766[name]
    root = tmp_path / "root"
    shutil.copytree(fixture_env["ROOT"] + "/var", root / "var", symlinks=True,
                    ignore=fixtures_copytree_ignore())
    wfile = root / "var/lib/portage/world"
    wfile.write_text(wfile.read_text() + "".join(f"{w}\n" for w in world))
    seed_updates_record(root)
    if kept is True:
        # #1472: a consumer no set reaches holds nothing, so a test of the hold lists it in @world.
        atoms = [a for a in _KEPT_CONSUMERS if any(c.startswith(a + "-") for c, *_ in installed)]
        wfile.write_text(wfile.read_text() + "".join(f"{a}\n" for a in atoms if a not in world))
    if kept == "vdb":
        # Kept by a depclean but outside the fast plan's walk: the only package that needs it is in
        # the world with no ebuild left.
        atoms = [a for a in _KEPT_CONSUMERS if any(c.startswith(a + "-") for c, *_ in installed)]
        wfile.write_text(wfile.read_text() + "dev-libs/p1473keep\n")
        installed = [*installed, ("dev-libs/p1473keep-1", " ".join(atoms), "")]
    for cpv, rdepend, depend, *slot in installed:
        entry = root / "var/db/pkg" / cpv
        entry.mkdir(parents=True)
        for key, text in (("CATEGORY", cpv.split("/")[0]), ("EAPI", "8"), ("SLOT", slot[0] if slot else "0"),
                          ("repository", "testrepo"), ("RDEPEND", rdepend)):
            (entry / key).write_text(text + "\n")
        if depend:
            (entry / "DEPEND").write_text(depend + "\n")
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


def _cp_766(cpv):
    return re.sub(r"-\d.*$", "", cpv)


def _bound_766(root):
    """Installed cps whose VDB entry records a `:slot/sub=` binding in any dependency key."""
    found = set()
    for entry in (root / "var/db/pkg").glob("*/*"):
        text = " ".join((entry / k).read_text() for k in ("DEPEND", "RDEPEND", "PDEPEND", "BDEPEND", "IDEPEND")
                        if (entry / k).exists())
        if re.search(r":[^\s/]+/[^\s=]+=", text):
            found.add(entry.parent.name + "/" + _cp_766(entry.name))
    return found


def _view_766(doc, bound, resolver):
    """(refusal rows, stale reinstalls) of one plan document, rows as (consumer cp, atom, provider)."""
    rows = {(_cp_766(r["consumer"]) if resolver else r["consumer"], r["atom"], r["provider"])
            for r in doc.get("stale-bindings", [])}
    reinstalls = {e["category"] + "/" + e["package"] for e in doc["entries"] if e.get("outcome") == "reinstall"}
    return rows, reinstalls & bound


def _differences_766(fast, resolver):
    """What the two views disagree on, at the consumer key: {} means the plans agree."""
    (frows, freinst), (rrows, rreinst) = fast, resolver
    fcons, rcons = {r[0] for r in frows}, {r[0] for r in rrows}
    found = {"consumers only the fast plan names": fcons - rcons,
             "consumers only the resolver names": rcons - fcons,
             "stale reinstalls only the fast plan lists": freinst - rreinst,
             "stale reinstalls only the resolver lists": rreinst - freinst}
    return {k: sorted(v) for k, v in found.items() if v}


def _both_766(mrg_binary, emerge_binary, env, solver, extra=()):
    """The fast plan and the resolver's `-uDN @world` on one ROOT as parsed documents; the pubgrub
    run must carry the closure trace, the default run none (the lesson of #765/#767)."""
    fast = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                          capture_output=True, text=True, env=env, check=False)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--json", "--update",
            "--deep", "--newuse", "--getbinpkg=n", *extra, "@world"]
    res = subprocess.run(argv, capture_output=True, text=True, check=False,
                         env={**env, "PORTUALE_PG_TRACE": "1"} if solver else env)
    for run in (fast, res):
        assert run.returncode == 0, (run.stdout, run.stderr)
    assert bool(re.search(r"^pg-", res.stderr, re.M)) == bool(solver), res.stderr[:300]
    docs = [hc.parse_json_output(run.stdout) for run in (fast, res)]
    assert all(d is not None for d in docs), (fast.stdout[:200], res.stdout[:200])
    return docs


_SOLVERS_766 = [pytest.param("", id="default"), pytest.param("pubgrub", id="pubgrub")]


_PULL_766 = ("dev-libs/p573virt", "=dev-libs/p569prov-5.42*", _NEW_766)
_VIRT_766 = "dev-libs/p569virt"
# Owner decision 2026-11-22: the shared VDB's p569virt-1, stale outside the walk, records
# `|| ( =…5.42* … ~dev-libs/p569core-1.0 )`. The fast plan reads that `||` best-visible first,
# finds no pin and rebuilds it (with p569core). Since #793 (owner Q1 (A), 2026-11-28) both
# solvers rebuild it too: a recorded `||` with an arm off the provider holds nothing back, so
# the tree decides. On the roots flagged `virt` all three plans therefore list it as a rebuild.


@pytest.mark.parametrize("solver", _SOLVERS_766)
@pytest.mark.parametrize("name, rows, reinstalls, virt", [
    pytest.param("ctl", set(), set(), False, id="ctl-nothing-stale"),
    pytest.param("r703", set(), set(), False, id="r703-provider-held-back"),
    # A recorded pin the tree ebuild lets go: both reinstall it (owner Q4(a), #769).
    pytest.param("r698", set(), {"dev-libs/p698rebuild", "dev-libs/p698reinst"}, True, id="r698-holder-route"),
    # Only the p569virt rebuild (owner decisions 2026-11-22 and 2026-11-28).
    pytest.param("prov", set(), set(), True, id="prov-consumer-outside-the-walk"),
    # A consumer inside the walk with the binding in DEPEND: both rebuild it.
    pytest.param("bdw", set(), {"dev-libs/p698rebuild"}, True, id="bdw-consumer-inside-the-walk"),
    # A recorded text that does not reduce: the tree decides on both sides (owner Q3(a)).
    pytest.param("unred", set(), {"dev-libs/p698rebuild"}, True, id="unred-tree-decides"),
    # Outside the walk, nothing holds it back: both rebuild it (owner Q1(a)).
    pytest.param("outr", set(), {"dev-libs/p698rebuild"}, True, id="outr-rebuilt-outside-the-walk"),
    # Outside the walk, binding only in DEPEND: silent on both sides (Q-A (i)).
    pytest.param("bdout", set(), set(), True, id="bdout-depend-only-outside"),
    # Outside the walk with a recorded pin the tree ebuild lets go: both reinstall it.
    pytest.param("outpin", set(), {"dev-libs/p698reinst"}, True, id="outpin-pin-outside"),
    pytest.param("pull", {_PULL_766}, {_VIRT_766}, False, id="pull-walked-consumer"),
    # A consumer with no ebuild left: both name it (owner Q2(b)); the rows differ by contract.
    pytest.param("gone", "dev-libs/p766gone", set(), True, id="gone-no-ebuild"),
    # #778: only a masked ebuild is left: named on both sides, like a missing one.
    pytest.param("a2", "dev-libs/hardmaskedpkg", set(), True, id="a2-masked-only-consumer"),
])
def test_766_the_two_plans_agree_on_the_stale_consumers(
    mrg_binary, emerge_binary, fixture_env, tmp_path, solver, name, rows, reinstalls, virt
):
    """Backlog #766, #768: charter property 1 (a `:=` binding the plan breaks is repaired or
    said) and property 5 (named). On these roots `mrg --plan-world` and `emerge -puDN @world`
    (both solvers) print the same refusal ROWS (consumer, atom, provider) and rebuild the same
    consumers. Where `virt` is set, all three also rebuild the shared VDB's out-of-walk
    `p569virt-1` through its recorded `||` arm `~p569core-1.0` (owner decisions 2026-11-22 and
    2026-11-28 Q1 (A), #793; S0's captures `LLM/evidence/02.793/before/compare-m1.txt`).
    Expected sets come from how each root is built (PMS `sec:slot-dep`) and from the owner's
    decisions of 2026-11-16 (Q1(a), Q3(a), Q-A (i)), 2026-11-22 and 2026-11-28, not from either
    program.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): on `pull` the consumer is listed in @world."""
    env = _root_766(fixture_env, tmp_path, name, kept=name == "pull")
    root = tmp_path / "root"
    fast_doc, res_doc = _both_766(mrg_binary, emerge_binary, env, solver)
    bound = _bound_766(root)
    fast, res = _view_766(fast_doc, bound, False), _view_766(res_doc, bound, True)
    if name == "pull":
        # #826 and #840, owner decision 2026-11-28 (the end state must be consistent; it supersedes
        # the older pin that a provider move the plan requires wins): both solvers hold the provider
        # and plan the older `p569pull-1`, so they name no stale consumer and rebuild none; the fast
        # plan still upgrades (reversal filed as a backlog entry).
        assert res == (set(), set()), res
        assert not any(e["package"] == "p569prov" and e.get("outcome") == "upgrade" for e in res_doc["entries"])
        return
    assert _differences_766(fast, res) == {}
    extra = {_VIRT_766} if virt else set()
    if isinstance(rows, str):  # no visible ebuild: the fast plan says so (null provider), the resolver names the provider
        assert fast == ({(rows, _BIND_766, None)}, reinstalls | extra), fast
        assert res == ({(rows, _BIND_766, _NEW_766)}, reinstalls | extra), res
    else:
        assert fast == (rows, reinstalls | extra), fast
        assert res == (rows, reinstalls | extra), res
    if virt:  # the rebuild can be built: the arm package is in the plan, on every side
        for doc in (fast_doc, res_doc):
            assert any(e["category"] + "/" + e["package"] == "dev-libs/p569core" and e.get("outcome") == "new"
                       for e in doc["entries"]), doc["entries"]


# (fast refusals, fast reinstalls, resolver refusals, resolver reinstalls) per root and solver.
_PINS_766 = {
    # bdw: the resolver's `p569virt` rebuild (no refusal row since #793, owner Q1 (A) 2026-11-28; the
    # expected sets are the three-plan agreement of S0's `compare-m1.txt` minus the bdeps A4 skips).
    "bdw": (set(), {"dev-libs/p698rebuild", _VIRT_766}, set(), {_VIRT_766}),
}


@pytest.mark.parametrize("solver", _SOLVERS_766)
@pytest.mark.parametrize("name, extra, klass", [
    # A4: under --usepkg bdeps are off, so the resolver does not read DEPEND (#769). Kept on purpose (owner Q5(c)):
    # --usepkg can mix prebuilt and to-be-built packages, a clean rule would hold only for --usepkgonly.
    pytest.param("bdw", ("--usepkg",), "A4", id="bdw-usepkg-A4"),
])
def test_766_the_known_differences_are_pinned_exactly(
    mrg_binary, emerge_binary, fixture_env, tmp_path, solver, name, extra, klass
):
    """Backlog #766: the differences between the fast plan and the resolver that probes found
    (`LLM/evidence/02.766/before/classes.txt`), each as the exact fast set and the exact resolver
    set. These pins record CURRENT behaviour, not what is right: a change to either side moves a
    pin and has to be judged, not absorbed."""
    env = _root_766(fixture_env, tmp_path, name)
    fast_doc, res_doc = _both_766(mrg_binary, emerge_binary, env, solver, extra)
    bound = _bound_766(tmp_path / "root")
    fast, res = _view_766(fast_doc, bound, False), _view_766(res_doc, bound, True)
    frows, freinst, rrows, rreinst = _PINS_766[name]
    assert fast == (frows, freinst), fast
    assert res == (rrows, rreinst), res


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_768_a_stale_consumer_with_no_ebuild_is_named(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #768, owner decision Q2(b) of 2026-11-16, charter property 5 (the cause is named):
    an installed package whose `:=` binding the plan breaks and that has no ebuild left cannot be
    rebuilt, so `emerge -puDN @world` names it in the stale-binding NOTE and in `--json`, on both
    solvers. The expected text is the owner's wording, not Portage's (Portage prints nothing)."""
    env = _root_766(fixture_env, tmp_path, "gone")
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--update",
            "--deep", "--newuse", "--getbinpkg=n"]
    text = subprocess.run([*argv, "@world"], capture_output=True, text=True, env=env, check=False)
    assert text.returncode == 0, text.stderr
    assert ("  dev-libs/p766gone-1: its dependency dev-libs/p569prov:0/5.42= was built against a sub-slot "
            "dev-libs/p569prov-5.44 does not have, and no visible ebuild of it is left to rebuild it from"
            ) in text.stdout.splitlines(), text.stdout
    doc = hc.parse_json_output(
        subprocess.run([*argv, "--json", "@world"], capture_output=True, text=True, env=env, check=False).stdout)
    rows = [r for r in doc["stale-bindings"] if r["consumer"] == "dev-libs/p766gone-1"]
    assert rows == [{"consumer": "dev-libs/p766gone-1", "atom": _BIND_766, "provider": _NEW_766,
                     "reason": "no ebuild"}], rows


@pytest.mark.parametrize("solver", _SOLVERS_766)
@pytest.mark.parametrize("flags", [("--update", "--deep", "--newuse"), ("--update", "--deep")], ids=["uDN", "uD"])
def test_770_both_solvers_rebuild_the_walked_installed_virtual(emerge_binary, fixture_env, tmp_path, solver, flags):
    """Backlog #770, PMS `dependencies.tex` `sec:slot-dep` and charter property 1 (a `:=` binding
    the plan breaks is repaired or said): `p569pull-2` moves `p569prov` to 5.44, so the installed
    `p569virt-1`, recorded on `p569prov:0/5.42=` and walked below `p569pull`, is rebuilt, on both
    solvers. The expected rows are derived from the root (the binding and the move), and equal the
    default solver's output; nothing comes from Portage. The provider row's `r` tag is not compared
    (pubgrub does not print it, backlog #780).
    SUPERSEDED for the rows by the owner rule of 2026-11-28 (the end state of a plan must be
    consistent, no installed package left with an unmet runtime dependency): the out-of-walk
    `p573virt-1` cannot follow 5.44, so both solvers now plan `p569pull-1` and keep the provider
    (#826 default solver, #840 pubgrub); the rebuild of `p569virt-1` no longer happens.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the consumer is listed in @world."""
    env = _root_766(fixture_env, tmp_path, "pull", kept=True)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", *flags, "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False,
                         env={**env, "PORTUALE_PG_TRACE": "1"} if solver else env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert bool(re.search(r"^pg-", run.stderr, re.M)) == bool(solver), run.stderr[:300]
    rows = [line for line in run.stdout.splitlines() if line.startswith("[ebuild")]
    # #826 and #840, owner decision 2026-11-28 (the end state must be consistent; it supersedes the
    # rule that a provider move the plan requires is followed): both solvers keep the provider at
    # 5.42 for the out-of-walk `p573virt-1` and plan `p569pull-1`, so nothing is rebuilt.
    assert any(re.match(r"\[ebuild  N     \] dev-libs/p569pull-1\b", line) for line in rows), rows
    assert not any("p569prov-5.44" in line or "p569virt" in line for line in rows), rows


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_781_a_plain_update_follows_a_provider_move_the_plan_requires(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #781, PMS `sec:slot-dep` and charter properties 1 and 5. Root `pull`,
    `emerge -pv --update @world` (no `--deep`): world `p569pull` becomes `-2`, whose tree ebuild
    needs `p569prov-5.44`, so the move is required, not optional. The installed `p569virt-1`
    recorded `p569prov:0/5.42=`; its tree ebuild offers `|| ( =p569prov-5.42* ... ~p569core-1.0 )`,
    so it can follow through the `p569core` arm and is rebuilt. pubgrub used to hold the provider
    back, plan `p569pull-1` and print a false "No visible version of p569virt accepts" note.
    The default solver half is unchanged. SUPERSEDED for pubgrub by the owner rule of 2026-11-28
    (the end state of a plan must be consistent): the out-of-walk `p573virt-1` cannot follow 5.44,
    so pubgrub holds the provider and plans `p569pull-1` again, with the true note (#840). The
    default solver joined at every depth in #842: the hold is a health guard, so a plain `--update`
    (no `--deep`) plans `p569pull-1` too. Owner rule 2026-11-28: the end state of a plan must be
    consistent, no installed package left with an unmet runtime dependency, whatever the user asked.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): both solvers take `p569pull-2` and `p569prov-5.44` and name
    `p573virt-1`."""
    env = _root_766(fixture_env, tmp_path, "pull")
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = [re.sub(r"^\[ebuild([^\]]*)\] (\S+?)(:\S+)?( \[.*?\])?( to .*)?$",
                   lambda m: m.group(1).replace(" ", "") + " " + m.group(2), line)
            for line in run.stdout.splitlines() if line.startswith("[ebuild")]
    for wanted in ("p569pull-2", "p569prov-5.44", "p569virt-1"):
        assert any(wanted in r for r in rows), rows
    _assert_left_behind(run.stdout)


_A10_PIN_773 = ("dev-libs/p573virt", "=dev-libs/p569prov-5.42*", _NEW_766)


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_773_a_consumer_whose_tree_pins_the_old_provider(mrg_binary, emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #773. Root `a10`: the installed `p573virt-1` recorded `p569prov:0/5.42=`, and its
    tree ebuild needs `=dev-libs/p569prov-5.42*`. PMS `sec:slot-dep` and charter property 1: a
    plan may not rebuild it against `p569prov-5.44`. The fast plan and the default solver keep the
    provider and rebuild the consumer; the fast plan no longer rebuilds the shared VDB's `p569virt-1`
    there (#777: its binding is not stale once the provider stays). pubgrub first kept the upgrade and named the consumer in the stale-binding
    NOTE (owner decision Q1 (A), 2026-11-22; plan `LLM/02.773-pubgrub-rebuild-against-tree-pin.opus.md`);
    since #791 (option B) it holds the provider back like the other two and says why
    (`test_791_*`).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): both solvers move `p569prov` and name `p573virt-1`, which no set needs."""
    env = _root_766(fixture_env, tmp_path, "a10")
    fast_doc, res_doc = _both_766(mrg_binary, emerge_binary, env, solver)
    bound = _bound_766(tmp_path / "root")
    fast, res = _view_766(fast_doc, bound, False), _view_766(res_doc, bound, True)
    # #1473: the fast plan moves the provider too.
    assert fast == ({("dev-libs/p573virt", _BIND_766, _NEW_766)}, {"dev-libs/p569virt"}), fast
    assert any(e["package"] == "p569prov" and e.get("outcome") == "upgrade" for e in fast_doc["entries"])
    # #1472: both solvers move it and name the consumer; `p569virt-1` is rebuilt.
    named = "=dev-libs/p569prov-5.42*" if solver else _BIND_766  # each names one of the two atoms
    assert res == ({("dev-libs/p573virt", named, _NEW_766)}, {"dev-libs/p569virt"}), res
    moved = {e["package"] for e in res_doc["entries"] if e.get("outcome") == "upgrade"}
    assert "p569prov" in moved, moved


def test_777_the_fast_plan_names_the_provider_a_seeded_consumer_holds(mrg_binary, fixture_env, tmp_path):
    """Backlog #777, charter property 5 (a hold-back is named) and property 3 (no needless work).
    Root `a10`, `mrg --plan-world --sort depend`: the installed `p573virt-1`, outside the world,
    has a stale binding and a tree that needs `=dev-libs/p569prov-5.42*`, so the plan rebuilds it
    and keeps the world's `p569prov` at 5.42. The header says so, and the shared VDB's `p569virt-1`,
    stale only while the provider was still moving, is not rebuilt (nor `p569core`, which only its
    `||` arm pulled in). Before: no line named the hold, and the plan listed `R p569virt-1` and
    `N p569core-1.0` (`LLM/evidence/02.777/before/a10.fast-txt.out`)."""
    env = _root_766(fixture_env, tmp_path, "a10", kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "[ebuild   R    ] dev-libs/p573virt-1:0" in run.stdout, run.stdout
    assert "p569virt" not in run.stdout and "p569core" not in run.stdout, run.stdout
    assert ("plan-world: dev-libs/p569prov:0 stays at 5.42, not 5.44: =dev-libs/p569prov-5.42* "
            "required by dev-libs/p573virt-1, which the plan rebuilds") in run.stderr, run.stderr


def test_777_a_provider_the_plan_moves_is_not_named_as_held(mrg_binary, fixture_env, tmp_path):
    """Backlog #777, charter property 5: no hold-back line when nothing holds. Root `prov`: nothing
    pins the provider, so it goes to 5.44 (since #841 root `pull` holds it: `test_841_*`)."""
    env = _root_766(fixture_env, tmp_path, "prov")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "stays at" not in run.stderr, run.stderr


def test_827_a_consumer_with_no_route_holds_the_provider_without_a_rebuild(mrg_binary, fixture_env, tmp_path):
    """Backlog #827, charter properties 1, 3 and 5. Root `a10pin`, `mrg --plan-world --sort depend`:
    the installed `p573virt-1`, outside the world, recorded its tree's pin `=dev-libs/p569prov-5.42*`
    and no version of it accepts 5.44, so the plan keeps `p569prov` at 5.42 and leaves `p573virt`
    alone: no `U p569prov`, no `R p573virt` (its binding is not stale), and the header names the hold
    instead of a stale binding. The health checker then finds no new failure on the `-v --json`
    plan. Before: `U p569prov-5.44` with `p573virt-1` left unmet
    (`LLM/evidence/02.827/before/a10pin.health.txt`)."""
    env = _root_766(fixture_env, tmp_path, "a10pin", kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "p569prov" not in run.stdout and "p573virt" not in run.stdout, run.stdout
    assert ("plan-world: dev-libs/p569prov:0 stays at 5.42, not 5.44: =dev-libs/p569prov-5.42* "
            "required by dev-libs/p573virt-1, which the plan keeps") in run.stderr, run.stderr
    assert "stale slot-operator binding" not in run.stderr, run.stderr
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend", "-v"],
                        capture_output=True, text=True, env=env, check=False)
    assert js.returncode == 0, (js.stdout, js.stderr)
    doc = hc.parse_json_output(js.stdout)
    found = [f for f in hc.check_document(doc, tmp_path / "root/var/db/pkg") if f.is_failure and not f.pre_existing]
    assert not found, found


def test_841_a_provider_the_plan_requires_is_held_and_the_requirer_moves_to_the_older_version(mrg_binary, fixture_env, tmp_path):
    """Backlog #841 (inverts `test_827_a_provider_the_plan_requires_is_upgraded_*`), charter
    property 1 and the owner rule of 2026-11-28: the end state of a plan is consistent, no installed
    package left with an unmet runtime dependency, whatever the user asked. Root `pull`,
    `mrg --plan-world`: the world's `p569pull-2` requires `p569prov-5.44`, but the out-of-walk
    `p573virt-1` cannot follow, so the plan installs `p569pull-1` (the older version that accepts
    5.42), keeps `p569prov` where it is and names the hold. The health checker finds no new failure
    on the `-v --json` plan. Before: `N p569pull-2` and `U p569prov-5.44` with `p573virt-1` left unmet
    (`LLM/evidence/02.841/before/pull.health.txt`). Same outcome as the default solver
    (`test_826_the_default_solver_installs_the_older_version_*`)."""
    env = _root_766(fixture_env, tmp_path, "pull", kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "[ebuild  N     ] dev-libs/p569pull-1:0" in run.stdout, run.stdout
    assert "p569pull-2" not in run.stdout and "p569prov" not in run.stdout, run.stdout
    assert ("plan-world: dev-libs/p569prov:0 stays at 5.42, not 5.44: =dev-libs/p569prov-5.42* "
            "required by dev-libs/p573virt-1, which the plan keeps") in run.stderr, run.stderr
    assert "stale slot-operator binding" not in run.stderr, run.stderr
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend", "-v"],
                        capture_output=True, text=True, env=env, check=False)
    assert js.returncode == 0, (js.stdout, js.stderr)
    doc = hc.parse_json_output(js.stdout)
    found = [f for f in hc.check_document(doc, tmp_path / "root/var/db/pkg") if f.is_failure and not f.pre_existing]
    assert not found, found


def _left_out_841(dropped):
    # #1510: the user named no such package, so there is nothing to drop from a request.
    return (
        f"!!! Cannot install {dropped} without leaving dev-libs/p573virt-1 unsatisfied: it needs the installed\n"
        f"!!! dev-libs/p569prov and no visible version of {dropped} works with it.\n"
        f"!!! Unmerge dev-libs/p573virt-1 to allow the move.\n"
    )


@pytest.mark.parametrize(("root", "dropped"), [
    pytest.param("a826only", ["dev-libs/p826only"], id="world-member"),
    pytest.param("a826dep", ["dev-libs/p826only", "dev-libs/p826dep"], id="needed-by-a-world-member"),
])
def test_841_a_package_with_no_version_that_accepts_the_hold_is_left_out(
        mrg_binary, fixture_env, tmp_path, root, dropped):
    """Backlog #841 and #1498, charter properties 1 and 5. Root `a826only`, `mrg --plan-world`:
    `p826only-1` is the only version and needs `p569prov-5.44`, which would leave the out-of-walk
    `p573virt-1` unmet. The provider stays, the plan goes on without the package and names it, the
    consumer and the provider, as `emerge -u @world` does. Root `a826dep`: the world holds `p826dep`,
    which needs `p826only`, so it is left out and named too."""
    env = _root_766(fixture_env, tmp_path, root, kept="vdb")
    vdb = tmp_path / "root/var/db/pkg"
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    built = _built_838(run)
    assert built, run.stdout
    assert not any(p.startswith(("dev-libs/p826", "dev-libs/p569prov-")) for p in built), run.stdout
    for name in dropped:
        assert run.stderr.count(_left_out_841(name)) == 1, run.stderr
    assert "emerge --unmerge dev-libs/p573virt\n" in run.stderr, run.stderr
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "-v", "--sort", "depend"],
                        capture_output=True, text=True, env=env, check=False)
    assert js.returncode == 0, (js.stdout, js.stderr)
    assert json.loads(js.stdout)["left-out"] == [
        {"package": name, "consumer": "dev-libs/p573virt-1", "provider": "dev-libs/p569prov"}
        for name in dropped
    ], js.stdout
    assert _new_failures_838(js, vdb) == []


@pytest.mark.parametrize("root", ["a1509", "a1509i"])
def test_1509_a_version_passed_over_for_a_left_out_package_is_named(mrg_binary, fixture_env, tmp_path, root):
    """Backlog #1509, charter property 5. `p1509dep-2` needs `p826only`, which is left out (#841), and
    `-1` does not: the plan installs (`a1509`) or keeps (`a1509i`) `-1` and says why not `-2`."""
    env = _root_766(fixture_env, tmp_path, root, kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world"], capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    built = _built_838(run)
    assert "dev-libs/p1509dep-2" not in built, run.stdout
    assert ("dev-libs/p1509dep-1" in built) == (root == "a1509"), run.stdout
    assert run.stderr.count(
        "plan-world: not dev-libs/p1509dep-2: it needs dev-libs/p826only, "
        "left out because of dev-libs/p573virt-1\n") == 1, run.stderr


@pytest.mark.parametrize(("root", "cpv", "needs", "held", "line"), [
    pytest.param("pull", "dev-libs/p569pull-2", "dev-libs/p569prov", True,
                 "plan-world: not dev-libs/p569pull-2: it needs a dev-libs/p569prov that "
                 "dev-libs/p573virt-1 does not accept\n", id="needs-the-held-provider"),
    pytest.param("a1509", "dev-libs/p1509dep-2", "dev-libs/p826only", False,
                 "plan-world: not dev-libs/p1509dep-2: it needs dev-libs/p826only, "
                 "left out because of dev-libs/p573virt-1\n", id="needs-a-left-out-one"),
])
def test_1512_every_passed_over_version_is_named_in_both_outputs(
        mrg_binary, fixture_env, tmp_path, root, cpv, needs, held, line):
    """Charter property 5: a version the plan passes over for an older one is named, also when what
    it needs is the held provider itself, and `--json` carries the same facts."""
    env = _root_766(fixture_env, tmp_path, root, kept="vdb")
    for args in ([], ["--json"]):
        run = subprocess.run([str(mrg_binary), "--plan-world", *args], capture_output=True, text=True,
                             env=env, check=False)
        assert run.returncode == 0, (run.stdout, run.stderr)
        assert run.stderr.count(line) == 1, run.stderr
    assert json.loads(run.stdout)["passed-over"] == [
        {"package": cpv, "needs": needs, "consumer": "dev-libs/p573virt-1", "held": held}
    ], run.stdout


@pytest.mark.parametrize("args", [["dev-libs/p826only"], ["emptytree"]])
def test_1508_plan_world_refuses_an_atom(mrg_binary, fixture_env, args):
    """Backlog #1508, charter property 5: the plan is always of `@world`, so an atom (or a mode written
    without `=`) is refused instead of ignored."""
    run = subprocess.run([str(mrg_binary), "--plan-world", *args], capture_output=True, text=True,
                         env=fixture_env, check=False)
    assert (run.returncode, run.stdout) == (2, ""), (run.stdout, run.stderr)
    assert run.stderr == (
        f"plan-world: it always starts from @world and takes no package atom, got {args[0]} "
        "(a mode is written --plan-world=MODE)\n"), run.stderr


def test_1508_check_world_refuses_an_atom(mrg_binary, fixture_env):
    """Backlog #1508, charter property 5: `--check-world` always checks `@world`."""
    run = subprocess.run([str(mrg_binary), "--check-world", "dev-libs/p826only"], capture_output=True,
                         text=True, env=fixture_env, check=False)
    assert (run.returncode, run.stdout) == (2, ""), (run.stdout, run.stderr)
    assert run.stderr == (
        "check-world: it always starts from @world and takes no package atom, got dev-libs/p826only\n"), run.stderr


def test_1508_plan_world_accepts_the_world_set(mrg_binary, fixture_env):
    run = subprocess.run([str(mrg_binary), "--plan-world", "@world"], capture_output=True, text=True,
                         env=fixture_env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)


@pytest.mark.parametrize("root", ["vdrop", "vorstale"])
def test_1511_a_binding_the_plan_breaks_is_rebuilt_though_the_tree_dropped_it(
        mrg_binary, fixture_env, tmp_path, root):
    """Backlog #1511, charter property 1 and PMS `sec:slot-dep`. The installed `p573virt-1` recorded
    `p838b:0/1=`, its tree ebuild no longer names `p838b`, and the plan moves it to sub-slot 2. The
    consumer is built again, as both solvers do, so its tree's pin keeps `p569prov` at 5.42. `vorstale`
    (#1497) records a `||` on `p569prov` too; the rebuild takes the tree's pin all the same."""
    env = _root_766(fixture_env, tmp_path, root, kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = {(e["package"], e["version"], e["outcome"]) for e in json.loads(run.stdout)["entries"]}
    assert ("p573virt", "1", "reinstall") in rows, (run.stdout, run.stderr)
    assert ("p838b", "2", "upgrade") in rows, run.stdout
    assert not any(p == "p569prov" for p, _, _ in rows), run.stdout
    assert "dev-libs/p569prov:0 stays at 5.42, not 5.44" in run.stderr, run.stderr
    assert _new_failures_838(run, tmp_path / "root/var/db/pkg") == []


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_791_pubgrub_holds_the_provider_a_pinned_consumer_cannot_follow(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #791 (option B of #773's Q1), PMS `sec:slot-dep` and charter properties 1 and 5.
    Root `a10`, `emerge -pv --update --deep @world`: the installed `p573virt-1` recorded
    `p569prov:0/5.42=` and its tree ebuild needs `=p569prov-5.42*`, and nothing else requires
    `p569prov-5.44`. Upgrading the provider would leave the consumer's binding stale with no rebuild
    able to repair it, so every solver keeps `p569prov` at 5.42. The default solver says so with its
    skip WARNING; pubgrub names the cause in the "cannot follow" NOTE. Expected: no `p569prov` row.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): pubgrub shows the abandoned outcome; the default solver is run with the
    consumer in @world."""
    env = _root_766(fixture_env, tmp_path, "a10", kept=not solver)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    if solver:
        _assert_left_behind(run.stdout, "p573virt-1")
        return
    assert "dev-libs/p569prov-5.44" not in "".join(l for l in run.stdout.splitlines() if l.startswith("[ebuild")), run.stdout
    if solver:
        assert "dev-libs/p573virt-1 needs =dev-libs/p569prov-5.42*" in run.stdout, run.stdout
        assert "No visible version of dev-libs/p573virt accepts dev-libs/p569prov-5.44." in run.stdout, run.stdout
        assert "are left with a dependency" not in run.stdout, run.stdout
    else:
        assert "needs: =dev-libs/p569prov-5.42*\n" in run.stdout, run.stdout


_SOLVERS_823 = _SOLVERS_766


@pytest.mark.parametrize("solver", _SOLVERS_823)
def test_823_a_consumer_recording_its_tree_pin_holds_the_provider(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #823, charter property 1 and PMS `sec:slot-dep`. Root `a10pin`: the installed
    `p573virt-1`, outside the world, recorded `=dev-libs/p569prov-5.42* dev-libs/p569prov:0/5.42=`
    (its tree ebuild's own text) and nothing requires `p569prov-5.44`. Upgrading the provider would
    leave its runtime dependency unmet, so the plan keeps `p569prov` at 5.42 and names the consumer,
    as on root `a10` (`test_791_*`; owner Q1 (A) of `LLM/02.823-out-of-walk-pin-holder.opus.md`).
    Portage 3.0.83 upgrades here (upstream bug 731150, not copied). The default solver joined in #826.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): pubgrub shows the abandoned outcome; the default solver is run with the
    consumer in @world."""
    env = _root_766(fixture_env, tmp_path, "a10pin", kept=not solver)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    if solver:
        _assert_left_behind(run.stdout, "p573virt-1")
        return
    assert "dev-libs/p569prov-5.44" not in "".join(l for l in run.stdout.splitlines() if l.startswith("[ebuild")), run.stdout
    assert "dev-libs/p573virt-1: its dependency" not in run.stdout, run.stdout
    if solver:
        assert "dev-libs/p573virt-1 needs =dev-libs/p569prov-5.42*" in run.stdout, run.stdout
    else:
        assert "needs: =dev-libs/p569prov-5.42*\n" in run.stdout, run.stdout


def _rows_826(stdout):
    return "".join(l for l in stdout.splitlines() if l.startswith("[ebuild"))


def _assert_left_behind(out, consumer="p573virt-1"):
    """#1472, charter property 1 (owner, 2026-12-28): a consumer a depclean removes holds nothing;
    the provider moves and the plan names the consumer."""
    assert "dev-libs/p569prov-5.44" in _rows_826(out), out
    assert f"\n  dev-libs/{consumer}: its dependency " in out, out


# Each root's consumer that cannot follow, and the providers it holds: name -> (installed, newest).
_HELD_1474 = {
    "a10": ("p573virt", ["p569prov"]),
    "a10pin": ("p573virt", ["p569prov"]),
    "a826mix": ("p573virt", ["p569prov"]),
    "a809": ("p809virt", ["p569prov"]),
    "pull": ("p573virt", ["p569prov"]),
    "dual": ("p838dual", ["p569prov", "p838b"]),
    "use": ("p573virt", ["p569prov"]),
}
_MOVES_1474 = {"p569prov": ("5.42", "5.44"), "p838b": ("1", "2")}


@pytest.mark.parametrize("args", [("--update",), ("--update", "--deep")], ids=["u", "uD"])
@pytest.mark.parametrize("root", list(_HELD_1474))
def test_pubgrub_holds_the_provider_for_a_consumer_in_the_world(emerge_binary, fixture_env, tmp_path, root, args):
    """Charter property 1: the roots on which the tests above show pubgrub leaving an abandoned
    consumer behind, with the consumer in @world. The provider stays at 5.42 and the plan names the
    consumer, once, as the default solver does."""
    env = _root_766(fixture_env, tmp_path, root, kept=True)
    run = subprocess.run([str(emerge_binary), "--solver=pubgrub", "--pretend", "--getbinpkg=n", *args, "@world"],
                         capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "[ebuild" in run.stdout, run.stdout
    assert "p569prov-5.44" not in _rows_826(run.stdout), run.stdout
    if root == "pull" and args == ("--update",):
        # The default walk's own plan is used here; it names the other consumer of the old sub-slot.
        assert "by:    dev-libs/p569virt-1 (installed)\n" in run.stdout, run.stdout
        return
    consumer, providers = _HELD_1474[root]
    for provider in providers:
        old, new = _MOVES_1474[provider]
        line = f"\n  not merged: {new} (dev-libs/{consumer}-1 needs =dev-libs/{provider}-{old}*)\n"
        assert run.stdout.count(line) == 1, run.stdout
    assert f"To let it move: emerge --unmerge dev-libs/{consumer}\n" in run.stdout, run.stdout


@pytest.mark.parametrize("args", [("--update",), ("--update", "--deep")], ids=["u", "uD"])
@pytest.mark.parametrize("root", ["prov", "r698", "outr"])
def test_pubgrub_names_no_consumer_for_a_provider_nothing_holds(emerge_binary, fixture_env, tmp_path, root, args):
    """Every consumer on these roots can follow the provider (or there is none): no hold note."""
    env = _root_766(fixture_env, tmp_path, root, kept=True)
    run = subprocess.run([str(emerge_binary), "--solver=pubgrub", "--pretend", "--getbinpkg=n", *args, "@world"],
                         capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "cannot follow" not in run.stdout, run.stdout


def _run_826(emerge_binary, fixture_env, tmp_path, solver, root, *args, kept=False):
    env = _root_766(fixture_env, tmp_path, root, kept)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", *args]
    return subprocess.run(argv, capture_output=True, text=True, check=False, env=env)


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_826_a_route_less_consumer_keeps_the_provider_and_the_holders_out(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #826, charter property "Dependencies hold" and owner rule 2026-11-28 (a package that
    stays installed is never left unmet; no request atom lifts the hold). Root `a826mix`,
    `emerge -pv -uD dev-libs/p569prov`: the out-of-walk `p573virt-1` recorded `=p569prov-5.42*` and
    no visible version accepts 5.44, so the provider stays at 5.42 and the holders with a route
    (`p698*`) do not co-upgrade, on both solvers. Expected rows come from the root, not from Portage.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the consumer is listed in @world."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "a826mix", "dev-libs/p569prov", kept=True)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = _rows_826(run.stdout)
    assert "p569prov-5.44" not in rows and "p698" not in rows, run.stdout
    assert "dev-libs/p573virt-1" in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_826_a_package_the_user_asks_for_does_not_move_the_provider(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #826, owner rule 2026-11-28: end state consistent. Root `a826mix`, default solver,
    `emerge -pv -uD @world`: `p698upg-2` needs 5.44, but moving the provider would leave
    `p573virt-1` unmet, so `p698upg` stays at 1 and the provider at 5.42; the skip WARNING names the
    consumer. `--solver=pubgrub` joined in #840 (the fast plan still upgrades: a backlog entry).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): pubgrub shows the abandoned outcome; the default solver is run with the
    consumer in @world."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "a826mix", "@world", kept=not solver)
    assert run.returncode == 0, (run.stdout, run.stderr)
    if solver:
        _assert_left_behind(run.stdout)
        return
    rows = _rows_826(run.stdout)
    assert "p569prov-5.44" not in rows and "p698upg-2" not in rows, run.stdout
    assert "dev-libs/p573virt-1" in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_826_both_solvers_keep_the_provider_for_consumers_outside_the_walk(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #826, owner rule 2026-11-28. Root `upgw`, `-uDN @world`: `p573virt-1` and
    `p698upg-1` are out of the walk and both record `=p569prov-5.42*`; the plan keeps the provider
    on both solvers (before: the default solver upgraded it and left both unmet).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the consumer is listed in @world."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "upgw", "--newuse", "@world", kept=True)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "p569prov-5.44" not in _rows_826(run.stdout), run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_826_the_default_solver_installs_the_older_version_that_keeps_the_provider(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #826, owner decision 2026-11-28: the end state must be consistent. Root `pull`,
    default solver, `-uD @world`: `p569pull-2` needs 5.44 and `p573virt-1` (out of the walk) cannot
    follow, so the plan installs `p569pull-1` and keeps `p569prov` at 5.42. Not the newest
    `p569pull`, and not an inconsistent plan. `--solver=pubgrub` too since #840: the owner rule of
    2026-11-28 supersedes the older "a provider move the plan requires wins".
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): pubgrub shows the abandoned outcome; the default solver is run with the
    consumer in @world."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "pull", "@world", kept=not solver)
    assert run.returncode == 0, (run.stdout, run.stderr)
    if solver:
        _assert_left_behind(run.stdout)
        return
    rows = _rows_826(run.stdout)
    assert "p569pull-1" in rows and "p569pull-2" not in rows and "p569prov-5.44" not in rows, run.stdout
    assert "dev-libs/p573virt-1" in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_826_a_package_with_no_consistent_version_is_refused(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #826: a plan never ends with an unmet dependency. Root `a826only`, `-uD @world` on both
    solvers (#840); `p826only-1` needs 5.44 and no set needs `p573virt-1`, so it holds nothing (#1472,
    owner 2026-12-28): the run succeeds, `p826only` is merged and `p573virt-1` is named."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "a826only", "@world")
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "dev-libs/p826only-1" in _rows_826(run.stdout), run.stdout
    _assert_left_behind(run.stdout)


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_826_a_request_for_the_new_version_ends_in_a_conflict_not_an_unmet_dependency(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #826 and #836, owner Q1 2026-11-28: no request atom lifts the hold. Root `a10pin`,
    `emerge -pv =dev-libs/p569prov-5.44` on both solvers: the request cannot be met, and the answer
    is an abort (exit 1) naming the consumer, not an upgrade that leaves `p573virt-1` unmet.
    SUPERSEDES the `--solver=pubgrub` pin that a versioned request upgrades the provider.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the consumer is listed in @world."""
    env = _root_766(fixture_env, tmp_path, "a10pin", kept=True)
    run = subprocess.run([str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend",
                          "--getbinpkg=n", "=dev-libs/p569prov-5.44"],
                         capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 1, (run.stdout, run.stderr)
    assert "p573virt-1" in run.stdout + run.stderr, run.stdout


_HINT_837 = "emerge --unmerge dev-libs/p573virt"


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_837_a_held_provider_says_the_one_thing_the_user_can_do(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #837, charter property 5 (a message gives the user something to do). Root `a10pin`,
    `emerge -pv -uD @world`: the provider stays at 5.42 for the route-less `p573virt-1`; both the
    default solver's skip WARNING and pubgrub's "cannot follow" NOTE now end the provider's block with
    the one action, unmerging the consumer. Before: the block named the consumer and said nothing
    about what to do (`LLM/evidence/02.841/before/`).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): nothing is held: the plan names `p573virt-1` and gives no unmerge line."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "a10pin", "@world")
    assert run.returncode == 0, (run.stdout, run.stderr)
    _assert_left_behind(run.stdout)
    assert _HINT_837 not in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_837_a_provider_nothing_holds_gets_no_hint(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #837: only a held provider carries the hint. Root `prov` upgrades the provider, so the
    output has no `--unmerge` line."""
    run = _run_826(emerge_binary, fixture_env, tmp_path, solver, "prov", "@world")
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "--unmerge" not in run.stdout + run.stderr, run.stdout


def test_837_the_fast_plan_hold_line_is_followed_by_the_action(mrg_binary, fixture_env, tmp_path):
    """Backlog #837, charter property 5. Root `a10pin`, `mrg --plan-world`: the line naming the hold
    is followed by one line with the action; a hold on a consumer the plan rebuilds (root `a10`) has
    none, since nothing needs unmerging there."""
    env = _root_766(fixture_env, tmp_path, "a10pin", kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    lines = run.stderr.splitlines()
    assert lines[-1] == "plan-world: to let dev-libs/p569prov:0 move: " + _HINT_837, run.stderr
    assert "which the plan keeps" in lines[-2], run.stderr
    env = _root_766(fixture_env, tmp_path / "again", "a10")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert "--unmerge" not in run.stderr, run.stderr


@pytest.mark.parametrize("args,root", [
    pytest.param(("--update", "--deep", "--backtrack=0"), "a10pin", id="a10pin-uD-backtrack0"),
    pytest.param(("--update", "--backtrack=0"), "a10pin", id="a10pin-u-backtrack0"),
    pytest.param(("--update",), "pull", id="pull-u"),
    pytest.param(("--update", "--deep"), "pull", id="pull-uD"),
])
@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_842_the_hold_runs_at_every_depth_and_with_backtrack_zero(emerge_binary, fixture_env, tmp_path, solver, args, root):
    """Backlog #842 and #839, owner rule 2026-11-28: the end state of a plan must be consistent, no
    installed package left with an unmet runtime dependency, whatever the user asked. The hold of
    #826 is a health guard, not a backtrack, so it runs under a plain `--update` (root `pull`), with
    `--deep`, and with `--backtrack=0` (root `a10pin`): `p569prov` stays at 5.42 for the out-of-walk
    `p573virt-1`, and `health_checker.py --vdb` finds no new unmet dependency in the `--json` plan.
    Before: the default solver upgraded the provider on `pull` without `--deep` and on `a10pin` at
    backtrack 0 (`LLM/evidence/02.842/before/`).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the hold cases list the consumer in @world; the others show the abandoned
    outcome."""
    # #1472: these cases show the abandoned outcome, the others the hold of a consumer in @world.
    left = (not solver and args == ("--update",)) or (bool(solver) and args != ("--update", "--backtrack=0"))
    env = _root_766(fixture_env, tmp_path, root, kept=not left)
    def go(*extra):
        return subprocess.run([str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend",
                               "--getbinpkg=n", *extra, *args, "@world"],
                              capture_output=True, text=True, check=False, env=env)

    run = go("--verbose")
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = _rows_826(run.stdout)
    if left:
        _assert_left_behind(run.stdout)
        return
    assert "p569prov-5.44" not in rows and "p569pull-2" not in rows, run.stdout
    assert ("p569pull-1" in rows) == (root == "pull"), run.stdout
    assert "p573virt-1" in run.stdout, run.stdout
    assert "stale slot-operator binding" not in run.stdout, run.stdout
    js = go("--verbose", "--json")
    assert js.returncode == 0, (js.stdout, js.stderr)
    doc = hc.parse_json_output(js.stdout)
    found = [f for f in hc.check_document(doc, tmp_path / "root/var/db/pkg") if f.is_failure and not f.pre_existing]
    assert not found, found


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_808_pubgrub_asks_for_the_arm_that_accepts_the_new_provider(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #808, PMS `sec:slot-dep` and charter properties 1 and 3. Root `a808`,
    `emerge -pv --update --deep @world`: the installed `p808virt-1` recorded `p569prov:0/5.42=`;
    its tree ebuild offers `|| ( =p569prov-5.42* p808other ) p569prov:=`, so it can follow the
    upgrade to 5.44 through `p808other`, which nothing in the plan pulls in. Both solvers merge
    `p808other` (new) and rebuild `p808virt` (the default solver's rows are the comparison)."""
    env = _root_766(fixture_env, tmp_path, "a808")
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = {m.group(2): m.group(1).replace(" ", "")
            for m in (re.match(r"^\[ebuild([^\]]*)\] (\S+?)(?::\S+)?(?: \[.*?\])?(?: to .*)?$", l)
                      for l in run.stdout.splitlines()) if m}
    assert rows["dev-libs/p569prov-5.44"].endswith("U"), rows
    assert rows["dev-libs/p808other-1"] == "N", rows
    assert rows["dev-libs/p808virt-1"].endswith("R"), rows
    assert "p808virt-1: its dependency" not in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_793_both_solvers_rebuild_the_recorded_or_consumer(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #793, PMS `sec:slot-dep` and charter properties 1 and 3, owner decision Q1 (A) of
    2026-11-28. Root `prov`, `emerge -pv --update --deep @world`: the shared VDB's `p569virt-1`
    (out of the walk) recorded `|| ( =p569prov-5.42* =...5.40* =...5.38* ~p569core-1.0 )` next to
    `p569prov:0/5.42=`. An `||` with an arm off the provider holds nothing back, so the provider
    goes to its newest (5.44) and the consumer is rebuilt through `~p569core-1.0`, on both
    solvers, with no stale-binding line for it. The expected rows are the owner's decision; S0's
    capture (`LLM/evidence/02.793/before/prov-m1.txt`) fixed them."""
    env = _root_766(fixture_env, tmp_path, "prov")
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = {m.group(2): m.group(1).replace(" ", "")
            for m in (re.match(r"^\[ebuild([^\]]*)\] (\S+?)(?::\S+)?(?: \[.*?\])?(?: to .*)?$", l)
                      for l in run.stdout.splitlines()) if m}
    assert rows["dev-libs/p569prov-5.44"].endswith("U"), rows
    assert rows["dev-libs/p569core-1.0"] == "N", rows
    assert rows["dev-libs/p569virt-1"] == "rR", rows
    assert "p569virt-1: its dependency" not in run.stdout, run.stdout
    assert "stale slot-operator binding" not in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_809_an_arm_that_cannot_be_merged_is_a_pin_not_an_abort(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #809, charter properties 1 and 5. Root `a809`, `emerge -pv --update --deep @world`:
    the tree of the installed `p809virt-1` accepts the new provider only through
    `|| ( ... dev-libs/p809missing )`, a package that does not exist. Both solvers keep
    `p569prov` at 5.42 and finish with exit code 0; pubgrub used to stop with
    "the requested targets depends on dev-libs/p809missing".
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): pubgrub shows the abandoned outcome; the default solver is run with the
    consumer in @world."""
    env = _root_766(fixture_env, tmp_path, "a809", kept=not solver)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    if solver:
        _assert_left_behind(run.stdout, "p809virt-1")
        return
    assert "p569prov-5.44" not in "".join(l for l in run.stdout.splitlines() if l.startswith("[ebuild")), run.stdout
    assert "p809virt-1" in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_780_a_holder_rebuild_is_tagged_and_named_without_a_deep_walk(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #780, charter property 5 (the plan says what causes a rebuild). Root `a808`
    (was `pull` until #840: the owner rule of 2026-11-28 holds the provider there),
    `emerge -pv --update @world` (no `--deep`): `p569prov` moves to 5.44, so the
    installed `p569virt-1` and `p808virt-1` (recorded `:0/5.42=`) are rebuilt. The default solver's rows are the
    comparison: the rebuild row carries the red `r` (`rR`) and the NOTE's "causes rebuilds for"
    block lists the consumer. pubgrub printed a bare `R` and no pair. The provider row's own `r`
    is not compared: the default solver tags it only when a slot conflict files it (#810)."""
    env = _root_766(fixture_env, tmp_path, "a808")
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = {m.group(2): m.group(1).replace(" ", "")
            for m in (re.match(r"^\[ebuild([^\]]*)\] (\S+?)(?::\S+)?(?: \[.*?\])?(?: to .*)?$", l)
                      for l in run.stdout.splitlines()) if m}
    assert rows["dev-libs/p569virt-1"] == "rR" and rows["dev-libs/p808virt-1"] == "rR", rows
    assert "causes rebuilds for:\n    (dev-libs/p569virt-1:0/0" in run.stdout, run.stdout


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_811_a_scanned_rebuild_under_a_deep_bound_gets_its_dependencies(emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #811, charter property 1 (a rebuilt package's dependencies hold). Root `pull`,
    `emerge -pv --update --deep=1 @world`: the installed `p569virt-1` is rebuilt for the new
    `p569prov` 5.44, and once the provider is 5.44 its tree `||` leaves only `~p569core-1.0`. The
    default solver's rows are the comparison: `N p569core-1.0` and `rR p569virt-1`. pubgrub
    printed the rebuild without `p569core`.
    SUPERSEDED by the owner rule of 2026-11-28 (the end state of a plan must be consistent): the
    out-of-walk `p573virt-1` cannot follow 5.44, so both solvers keep the provider, plan
    `p569pull-1` and rebuild nothing (#826 default solver, #840 pubgrub).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the consumer is listed in @world."""
    env = _root_766(fixture_env, tmp_path, "pull", kept=True)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep=1", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = {m.group(2): m.group(1).replace(" ", "")
            for m in (re.match(r"^\[ebuild([^\]]*)\] (\S+?)(?::\S+)?(?: \[.*?\])?(?: to .*)?$", l)
                      for l in run.stdout.splitlines()) if m}
    # Both solvers keep the provider for the out-of-walk `p573virt-1`, so no rebuild is needed.
    assert "dev-libs/p569virt-1" not in rows and "dev-libs/p569prov-5.44" not in rows, rows
    assert rows["dev-libs/p569pull-1"] == "N", rows


def test_766_the_agreement_check_can_fail():
    """A self-test of the comparison: documents that differ are reported, so a green agreement
    test is not vacuous. Hand-made views, no program run."""
    row = ("a/b", "c/d:0/1=", None)
    assert _differences_766(({row}, {"a/b"}), ({row}, {"a/b"})) == {}
    assert _differences_766(({row}, set()), (set(), set())) == {
        "consumers only the fast plan names": ["a/b"]}
    assert _differences_766((set(), set()), ({row}, {"x/y"})) == {
        "consumers only the resolver names": ["a/b"],
        "stale reinstalls only the resolver lists": ["x/y"]}


# --- backlog #764: the fast plan's build-time closure is one level deep ----------------------------
#
# `build_time_used` protects only the DIRECT targets of a package's build-kind edges, so the runtime
# edges of a build tool are cut one level down (`crates/portage-world/src/order.rs`). PMS 8.1
# (`dependencies.tex`, "installed and usable") would want the tool's whole runtime closure present
# first; charter 2/2a, as the owner ruled it in #749 and on 2026-11-15, is literal and does not. These
# three shapes (`LLM/02.764-build-closure.opus.md` sec. 1, orders derived by hand from the cut rule)
# pin what that costs. Expected rows come from the rule, "literal clean/failure" from the literal
# checker (`hc`), the late package from the PMS over the fixture's declared deps.

def _plan_764(mrg_binary, fixture_env, tmp_path, atom):
    """The w764 rows and stderr of `--plan-world --json --sort depend` for a world holding `atom`
    on an empty VDB (like `test_740`), and the literal checker's failures on that plan."""
    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text(atom + "\n")
    (root / "var/db/pkg").mkdir(parents=True)
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    run = subprocess.run(
        [str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert run.returncode == 0, run.stderr
    doc = hc.parse_json_output(run.stdout)
    rows = [e["package"] for e in doc["entries"] if e["package"].startswith("w764")]
    assert rows, "no w764 rows: the fixtures are missing"
    found = [f for f in hc.check_document(doc, root / "var/db/pkg") if f.is_failure and not f.pre_existing]
    return rows, run.stderr, found


def test_764_a_tool_runtime_dependency_on_a_cut_cycle_lands_after_its_consumer(
    mrg_binary, fixture_env, tmp_path
):
    """Shape V2 (`w764a*`): `ab` builds with `at`, `at` runs with `am`, `am -> au -> ax -> am` is a
    runtime cycle. Only `at` is protected, so the cycle is cut at `(am,au)` and `au`, the runtime
    dependency of `am` (depth 2 of the tool `at`), merges AFTER `ab`: PMS 8.1 would call `at`
    unusable at `ab`. The literal checker (charter 2/2a, #749) is clean; that is the documented
    limitation, owner ruling 2026-11-15."""
    rows, _, found = _plan_764(mrg_binary, fixture_env, tmp_path, "dev-libs/w764ab")
    assert rows == ["w764am", "w764at", "w764ab", "w764ax", "w764au"], rows
    assert found == [], found
    assert rows.index("w764au") > rows.index("w764ab")  # the late package


def test_764_an_unavoidable_late_tool_dependency_is_literal_legal(mrg_binary, fixture_env, tmp_path):
    """Shape V1 (`w764c*`): as V2 but the runtime dependency `cu` of the tool's `cm` builds with the
    consumer `cb` (`cu -B-> cb`), so `cu` after `cb` is the only legal order (PMS-genuine). The cut
    `(cm,cu)` gives it; propagating the build-used status down the runtime closure would leave the
    cycle uncuttable and the walk would put `cu` first, a literal `build-order` failure."""
    rows, _, found = _plan_764(mrg_binary, fixture_env, tmp_path, "dev-libs/w764cb")
    assert rows == ["w764cm", "w764ct", "w764cb", "w764cu"], rows
    assert found == [], found


def test_788_the_v3_order_is_repaired(mrg_binary, fixture_env, tmp_path):
    """Shape V3 (`w764d*`): `db -B-> dt`, `dt -R-> du`, `du -B-> db`. `dt` is build-used so its
    runtime edge is not cuttable and the name-ordered walk puts `du` before `db`, which the literal
    checker would fail although `dt, db, du` is legal. The plan moves `db`, with the row `dt` it
    needs to build, before `du` and prints no line (charter 2 and 2a; owner answer Q2 (A) of
    2026-11-28). The walk's own order is still `du, dt, db` (Rust pin in `order.rs`)."""
    rows, err, found = _plan_764(mrg_binary, fixture_env, tmp_path, "dev-libs/w764db")
    assert rows == ["w764dt", "w764db", "w764du"], rows
    assert "before its build dependency" not in err, err
    assert found == [], found


# --- backlog #772: a cycle line only for a build need the produced order really breaks ------------
#
# The line used to list every build-time strongly connected component, whether or not the order it
# came with built anything early. Now it is a check of the final rows: a build atom whose target is
# merged later, that nothing installed (and still present) or earlier meets. Expected text from the
# owner's decision Q2/Q3 of 2026-11-16; charter 2/2a/5 and PMS `dependencies.tex:340`, `:348-350`
# (the `=` operator binds a `DEPEND` dependency only).

def _plan_772(mrg_binary, fixture_env, tmp_path, world, installed):
    """stderr lines about cycles and the literal failures of `--plan-world --json --sort depend`
    on a scratch ROOT whose world holds `world` and whose VDB holds `installed` (cpv -> SLOT), and
    the w772 rows in plan order."""
    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("".join(f"{w}\n" for w in world))
    (root / "var/db/pkg").mkdir(parents=True)
    for cpv, slot in installed.items():
        entry = root / "var/db/pkg" / cpv
        entry.mkdir(parents=True)
        for key, text in (("CATEGORY", cpv.split("/")[0]), ("EAPI", "8"), ("SLOT", slot), ("repository", "testrepo")):
            (entry / key).write_text(text + "\n")
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    run = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, run.stderr
    doc = hc.parse_json_output(run.stdout)
    rows = [e["package"] for e in doc["entries"] if e["package"].startswith("w772")]
    assert rows, "no w772 rows: the fixtures are missing"
    found = [f for f in hc.check_document(doc, root / "var/db/pkg") if f.is_failure and not f.pre_existing]
    lines = [line for line in run.stderr.splitlines() if "build cycle" in line or "before its build dependency" in line]
    return lines, found, rows


@pytest.mark.parametrize("world, installed", [
    pytest.param(["dev-libs/w772aone", "dev-libs/w772atwo"],
                 {"dev-libs/w772aone-1": "0", "dev-libs/w772atwo-1": "0"}, id="w772a-both-installed"),
    pytest.param(["dev-libs/w772cuser", "dev-libs/w772cslot"],
                 {"dev-libs/w772cuser-1": "0", "dev-libs/w772cslot-1": "1"}, id="w772c-older-slot-installed"),
    pytest.param(["dev-libs/w772euser", "dev-libs/w772eprov"],
                 {"dev-libs/w772euser-1": "0", "dev-libs/w772eprov-1": "0/1"}, id="w772e-bdepend-slot-operator"),
])
def test_772_a_cycle_the_installed_versions_satisfy_is_not_reported(mrg_binary, fixture_env, tmp_path, world, installed):
    """A build cycle whose late edge the installed version meets (any slot the atom allows; a
    `:=` only in `BDEPEND` is no binding) breaks nothing: charter 2a asks that a build
    dependency be installed before, not that it be in this plan earlier."""
    lines, found, _ = _plan_772(mrg_binary, fixture_env, tmp_path, world, installed)
    assert lines == [], lines
    assert found == [], found


def test_772_an_unmet_build_cycle_names_its_real_path(mrg_binary, fixture_env, tmp_path):
    """Control, charter 2a: the same cycle with nothing installed has no legal order, and the
    line names the real build path, once."""
    lines, _, _ = _plan_772(mrg_binary, fixture_env, tmp_path, ["dev-libs/w772bone", "dev-libs/w772btwo"], {})
    assert lines == [
        'plan-world: build cycle: dev-libs/w772btwo:0 -> dev-libs/w772bone:0 -> dev-libs/w772btwo:0; '
        'this order builds dev-libs/w772btwo:0 before its build dependency "dev-libs/w772bone", merged later '
        '(disable a USE flag on one of these packages to break the cycle)'], lines


def test_788_a_moved_binding_need_is_avoided_by_building_the_provider_first(mrg_binary, fixture_env, tmp_path):
    """PMS `dependencies.tex:348-350`; owner answer Q1 (A) of 2026-11-28: building `w772dprov` first
    is legal (its BDEPEND on `w772duser` is met by the installed `w772duser-1`), so the plan takes
    that order and prints no line. Before the repair the plan printed the late-need line."""
    lines, found, rows = _plan_772(mrg_binary, fixture_env, tmp_path, ["dev-libs/w772duser", "dev-libs/w772dprov"],
                                   {"dev-libs/w772duser-1": "0", "dev-libs/w772dprov-1": "0/1"})
    assert lines == [], lines
    assert found == [], found
    assert rows.index("w772dprov") < rows.index("w772duser"), rows


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_774_a_masked_only_version_is_not_a_route(mrg_binary, emerge_binary, fixture_env, tmp_path, solver):
    """Backlog #774, charter property 1 (a kept package keeps its dependencies; the user can only
    install a visible version): `p774mask-2` accepts `p569prov-5.44` but is keyword-masked, so the
    installed `p774mask-1` (pinned to 5.42) has no route. Both plans keep the provider and the
    holder where they are and neither plans the masked version. Before the fix the resolver took
    the masked version as the route and the whole `-puDN @world` failed. Expected set: the root is
    built so (PMS `sec:slot-dep`, `KEYWORDS`), not taken from either program."""
    env = _root_766(fixture_env, tmp_path, "w774")
    fast_doc, res_doc = _both_766(mrg_binary, emerge_binary, env, solver)
    for label, doc in (("fast", fast_doc), ("resolver", res_doc)):
        moved = {e["category"] + "/" + e["package"] for e in doc["entries"]
                 if e.get("outcome") in ("new", "upgrade", "reinstall", "downgrade")}
        assert not moved & {"dev-libs/p569prov", "dev-libs/p774mask"}, (label, moved)
        assert not any(e.get("version") == "2" and e["package"] == "p774mask" for e in doc["entries"]), label


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_775_the_two_plans_agree_when_the_newest_holder_pins_the_old_provider(
    mrg_binary, emerge_binary, fixture_env, tmp_path, solver
):
    """Backlog #775 (S0 result), charter property 1: `p775pick-1` is installed and accepts the new
    provider, the newest visible `p775pick-2` pins the old one. The two plans do not differ on
    the stale-binding verdict: neither refuses, both take the holder to 2, and the provider stays
    at 5.42 in the resolver. The refusal the entry predicted ("the fast plan tests 2 and refuses
    by name") does not appear."""
    env = _root_766(fixture_env, tmp_path, "w775")
    fast_doc, res_doc = _both_766(mrg_binary, emerge_binary, env, solver)
    for label, doc in (("fast", fast_doc), ("resolver", res_doc)):
        assert not doc.get("stale-bindings"), (label, doc.get("stale-bindings"))
        assert [e["version"] for e in doc["entries"] if e["package"] == "p775pick"] == ["2"], label


def test_787_a_tied_or_group_keeps_the_installed_slot(mrg_binary, fixture_env, tmp_path):
    """Backlog #787, owner answer Q1 (B) of 2026-11-28: `w787user` needs
    `|| ( w787p:2 w787p:1 )`, slot 1 is installed and both slots' best versions match their arm.
    The plan keeps slot 1 and pulls no new slot. Expected behaviour is the owner's decision
    (charter property 3 is met by either arm), not Portage's (which, under --update, keeps the
    newer slot's arm first, `dep_check.py:738-810`)."""
    root = tmp_path / "root"
    shutil.copytree(fixture_env["ROOT"] + "/var", root / "var", symlinks=True,
                    ignore=fixtures_copytree_ignore())
    wfile = root / "var/lib/portage/world"
    wfile.write_text(wfile.read_text() + "dev-libs/w787user\n")
    seed_updates_record(root)
    for cpv, slot, rdepend in (("dev-libs/w787user-1", "0", "|| ( dev-libs/w787p:2 dev-libs/w787p:1 )"),
                               ("dev-libs/w787p-1", "1", "")):
        entry = root / "var/db/pkg" / cpv
        entry.mkdir(parents=True)
        for key, text in (("CATEGORY", "dev-libs"), ("EAPI", "8"), ("SLOT", slot),
                          ("repository", "testrepo"), ("RDEPEND", rdepend)):
            (entry / key).write_text(text + "\n")
    env = dict(fixture_env, ROOT=str(root), PORTAGE_RUNNING_ROOT=str(root))
    run = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, run.stderr
    doc = hc.parse_json_output(run.stdout)
    assert doc is not None, run.stdout
    assert not [e for e in doc["entries"] if e["package"] == "w787p" and e["slot"] == "2"], doc["entries"]


def test_787_the_installed_slot_still_gets_its_newest_visible_version(mrg_binary, fixture_env, tmp_path):
    """Backlog #787, owner requirement of 2026-11-28, charter property 3 (each package ends at the
    best visible version that fits the constraints): installed `w787p-1` (slot 1) has a newer
    visible `w787p-1.1` in the same slot. Choosing the slot-1 arm of `w787user`'s
    `|| ( w787p:2 w787p:1 )` must not freeze `1`: the plan upgrades slot 1 to `1.1` and still
    pulls no slot 2."""
    root = tmp_path / "root"
    shutil.copytree(fixture_env["ROOT"] + "/var", root / "var", symlinks=True,
                    ignore=fixtures_copytree_ignore())
    wfile = root / "var/lib/portage/world"
    wfile.write_text(wfile.read_text() + "dev-libs/w787user\n")
    seed_updates_record(root)
    for cpv, slot, rdepend in (("dev-libs/w787user-1", "0", "|| ( dev-libs/w787p:2 dev-libs/w787p:1 )"),
                               ("dev-libs/w787p-1", "1", "")):
        entry = root / "var/db/pkg" / cpv
        entry.mkdir(parents=True)
        for key, text in (("CATEGORY", "dev-libs"), ("EAPI", "8"), ("SLOT", slot),
                          ("repository", "testrepo"), ("RDEPEND", rdepend)):
            (entry / key).write_text(text + "\n")
    env = dict(fixture_env, ROOT=str(root), PORTAGE_RUNNING_ROOT=str(root))
    run = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, run.stderr
    doc = hc.parse_json_output(run.stdout)
    assert doc is not None, run.stdout
    rows = [(e["slot"], e["version"], e["outcome"]) for e in doc["entries"] if e["package"] == "w787p"]
    assert rows == [("1", "1.1", "upgrade")], rows


def _slot_rows_830(mrg_binary, fixture_env, tmp_path, world_atom, mode):
    """The `w787p` rows of `mrg --plan-world<mode>` for a root where only slot 1 of `w787p` is
    installed and `world_atom` plus `w787p:1` are added to the world file (a slot nothing reaches
    gets no row, so slot 1 is named to make it a reached slot)."""
    root = tmp_path / "root"
    shutil.copytree(fixture_env["ROOT"] + "/var", root / "var", symlinks=True,
                    ignore=fixtures_copytree_ignore())
    wfile = root / "var/lib/portage/world"
    wfile.write_text(wfile.read_text() + world_atom + "\ndev-libs/w787p:1\n")
    seed_updates_record(root)
    entry = root / "var/db/pkg/dev-libs/w787p-1"
    entry.mkdir(parents=True)
    for key, text in (("CATEGORY", "dev-libs"), ("EAPI", "8"), ("SLOT", "1"),
                      ("repository", "testrepo"), ("RDEPEND", "")):
        (entry / key).write_text(text + "\n")
    env = dict(fixture_env, ROOT=str(root), PORTAGE_RUNNING_ROOT=str(root))
    run = subprocess.run([str(mrg_binary), "--plan-world" + mode, "--json", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, run.stderr
    doc = hc.parse_json_output(run.stdout)
    assert doc is not None, run.stdout
    return [(e["slot"], e["version"], e["outcome"]) for e in doc["entries"] if e["package"] == "w787p"]


@pytest.mark.parametrize("mode", ["", "=emptytree"])
@pytest.mark.parametrize("world_atom", ["dev-libs/w787p:2", "dev-libs/w830plain"],
                         ids=["asked-in-world", "plain-dependency"])
def test_830_a_new_slot_is_proposed_when_asked_or_plainly_needed(
    mrg_binary, fixture_env, tmp_path, world_atom, mode
):
    """Backlog #830, charter property 3 (a slot the user asked for, or that a plain dependency
    needs, is proposed): only slot 1 of `w787p` is installed, the world names `w787p:2` or
    `w830plain` (plain `RDEPEND="dev-libs/w787p:2"`, no `||`). The plan adds slot 2 at its
    newest version and still upgrades slot 1 to `1.1` (property 2, the #787 rule). The `||`
    choice of #787 does not reach either shape."""
    rows = _slot_rows_830(mrg_binary, fixture_env, tmp_path, world_atom, mode)
    assert ("2", "2", "new") in rows, rows
    assert ("1", "1.1", "upgrade") in rows, rows


# --- backlog #838, #843: shapes the hold's required-move test left open ----------------------------
# Expected behaviour is the charter ("Dependencies hold") and the owner rule of 2026-11-28 (the end
# state of a plan is consistent, no installed package left with an unmet runtime dependency, whatever
# the user asked), judged by `health_checker.py --vdb` on the `-v --json` plan. Captures:
# `LLM/evidence/02.838/`.


def _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, name, kept=False):
    """The `-v --json` plan of each planner on root `name`: default solver, pubgrub, `mrg --plan-world`,
    as (label, text run, json run, vdb)."""
    env = _root_766(fixture_env, tmp_path, name, kept)
    vdb = tmp_path / "root/var/db/pkg"
    out = []
    for label, argv in (
        ("default", [str(emerge_binary)]),
        ("pubgrub", [str(emerge_binary), "--solver=pubgrub"]),
    ):
        full = [*argv, "--pretend", "--verbose", "--update", "--deep", "--getbinpkg=n", "@world"]
        text = subprocess.run(full, capture_output=True, text=True, check=False, env=env)
        js = subprocess.run([*full[:-1], "--json", "@world"], capture_output=True, text=True, check=False, env=env)
        out.append((label, text, js, vdb))
    text = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                          capture_output=True, text=True, check=False, env=env)
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "-v", "--sort", "depend"],
                        capture_output=True, text=True, check=False, env=env)
    out.append(("fast", text, js, vdb))
    return out


def _new_failures_838(js, vdb):
    """What `health_checker.py --vdb` finds in a plan portuale would run: none for a refused plan."""
    doc = hc.parse_json_output(js.stdout)
    assert doc is not None, js.stdout[:300]
    if hc.refusal(doc):
        return []
    return [f for f in hc.check_document(doc, vdb) if f.is_failure and not f.pre_existing]


def _built_838(text):
    return {m.group(1) for m in (re.match(r"^\[ebuild[^\]]*\] (\S+?)(?::\S+)?(?: \[.*?\])?(?: to .*)?(?: \d+ KiB)?$", l)
                                for l in text.stdout.splitlines()) if m}


def test_838_a_blocker_that_needs_the_old_provider_is_refused_or_holds_it(
    mrg_binary, emerge_binary, fixture_env, tmp_path
):
    """Backlog #838. Root `old`: the world's `p838old-1` has `!>=p569prov-5.44` and the provider is in the
    world, so the move and the blocker meet: both solvers refuse (rc 1, the unsatisfied block), which is a
    consistent end state, and so does the fast plan since #845. Root `oldc` adds the pinned
    `p573virt-1`: the provider stays at 5.42, `p838old-1` installs, and all three plans are clean. Already
    right before #838; mutation, run once: `!>=p569prov-5.50` in the ebuild makes `old` plan with rc 0.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): on `oldc` the consumer is listed in @world."""
    for name, rc in (("old", 1), ("oldc", 0)):
        plans = _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path / name, name, kept=True)
        for label, text, js, vdb in plans:
            if label == "fast":
                # Since #845 the fast plan applies the blocker rule too: it refuses `old` as well.
                if rc:
                    assert text.returncode == 1 and text.stdout == "", (text.stdout, text.stderr)
                    assert "Cannot install dev-libs/p838old-1" in text.stderr, text.stderr
                else:
                    assert "p838old-1" in text.stdout, text.stdout
                continue
            assert text.returncode == rc, (name, label, text.stdout, text.stderr)
            assert _new_failures_838(js, vdb) == [], (name, label)
            if name == "oldc":
                assert "p569prov-5.44" not in "".join(_built_838(text)), (label, text.stdout)
                assert "dev-libs/p838old-1" in _built_838(text), (label, text.stdout)


def test_838_a_use_conditional_requirement_with_the_flag_on_is_seen(
    mrg_binary, emerge_binary, fixture_env, tmp_path
):
    """Backlog #838, charter property "Dependencies hold". Root `use`: `p838use-2` needs
    `=p569prov-5.44*` only through `flag? ( ... )`, the flag on by default, and `p573virt-1` (out of the
    walk) pins 5.42. All three planners install `p838use-1` and keep the provider; the plans are clean on
    `health_checker.py --vdb`. Already right before #838 (S0: `LLM/evidence/02.838/before/use.*`). What it
    isolates: the requirement exists only through the enabled flag; the fixture with `-flag` plans
    `p838use-2` (mutation, run once: IUSE `-flag` in the ebuild and its cache entry).
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): every planner takes `p838use-2` and names `p573virt-1`."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, "use"):
        assert text.returncode == 0, (label, text.stdout, text.stderr)
        built = _built_838(text)
        assert "dev-libs/p838use-2" in built, (label, built)
        if label != "fast":
            _assert_left_behind(text.stdout)
            continue
        assert "dev-libs/p569prov-5.44" in built, (label, built)
        _assert_abandoned_1473(text.stderr, "p573virt")


@pytest.mark.parametrize("name, older", [
    pytest.param("dual", True, id="dual-first-provider-needed-by-a-package"),
    pytest.param("dualb", False, id="dualb-neither-needed"),
    pytest.param("duala", True, id="duala-second-provider-not-in-the-world"),
])
def test_838_a_consumer_recording_two_pins_holds_both_providers(
    mrg_binary, emerge_binary, fixture_env, tmp_path, name, older
):
    """Backlog #838 (review D4), charter property "Dependencies hold". The out-of-walk `p838dual-1` records
    a pin on `p569prov` and on `p838b`. Root `dual`: the world's `p569pull-2` needs 5.44 and `p838b` would
    move to 2; every planner keeps both providers and installs `p569pull-1`. The scan files one refusal per
    consumer, so the default solver used to hold the first provider only, and its held walk was discarded
    for the second: the plan moved both and left `p838dual-1` unmet (four findings,
    `LLM/evidence/02.838/before/dual.df.health.txt`). `dualb` has no package needing the move, `duala` has
    `p838b` outside the world.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): `dualb` lists the consumer in @world; on `dual` and `duala` every planner
    moves the providers and names it."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, name, kept=name == "dualb"):
        assert text.returncode == 0, (label, text.stdout, text.stderr)
        built = _built_838(text)
        if name != "dualb":  # #1472
            assert {"dev-libs/p569prov-5.44", "dev-libs/p569pull-2"} <= built, (label, built)
            if label == "fast":
                _assert_abandoned_1473(text.stderr, "p838dual")
            else:
                assert "\n  dev-libs/p838dual-1: its dependency " in text.stdout, (label, text.stdout)
            continue
        assert not any(p.startswith(("dev-libs/p569prov-", "dev-libs/p838b-", "dev-libs/p569pull-2")) for p in built), (label, built)
        assert ("dev-libs/p569pull-1" in built) == older, (label, built)
        assert _new_failures_838(js, vdb) == [], label


@pytest.mark.parametrize("solver", _SOLVERS_766)
def test_838_a_consumer_in_the_walk_that_pins_one_provider_and_binds_another(
    emerge_binary, fixture_env, tmp_path, solver
):
    """Backlog #838 (the refusal only the pubgrub scan files, `tree_pin_refuses`). Root `a10d`: the world
    holds `p569prov` and `p838dual`, installed with a binding on the first provider and a pin on `p838b`.
    Both providers stay on both solvers and the plan is clean on `health_checker.py --vdb`. Already right
    before #838. What it isolates: the consumer's tree pin on the second provider next to a plain binding
    on the first (mutation, run once: `p838dual-1` without `=p838b-1*` in its ebuild moves `p838b` to 2)."""
    env = _root_766(fixture_env, tmp_path, "a10d")
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            "--update", "--deep", "--getbinpkg=n", "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    built = _built_838(run)
    assert not any(p.startswith(("dev-libs/p569prov-", "dev-libs/p838b-")) for p in built), built
    js = subprocess.run([*argv[:-1], "--json", "@world"], capture_output=True, text=True, check=False, env=env)
    assert _new_failures_838(js, tmp_path / "root/var/db/pkg") == []


@pytest.mark.parametrize("name", ["pull", "dual"])
def test_843_the_fast_plan_chooses_the_or_arm_against_the_held_provider(
    mrg_binary, fixture_env, tmp_path, name
):
    """Backlog #843, charter property 3 (no needless work). Roots `pull` and `dual`,
    `mrg --plan-world --sort depend`: the plan holds `p569prov` at 5.42, so the `||` of the walked
    `p569virt-1` (`=p569prov-5.42* ... ~p569core-1.0`) is met by the held provider and `p569core` is not
    planned. The default solver's plan is the comparison (it never listed it). Before: `N p569core-1.0`
    (`LLM/evidence/02.841/after/pull.fast-txt.out`); health clean either way."""
    env = _root_766(fixture_env, tmp_path, name, kept="vdb")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "p569core" not in run.stdout and "[ebuild  N     ] dev-libs/p569pull-1:0" in run.stdout, run.stdout
    assert "stays at 5.42" in run.stderr, run.stderr


def test_838_a_plain_update_on_pull_names_only_the_consumer_that_cannot_follow(emerge_binary, fixture_env, tmp_path):
    """Backlog #838 and #846 (the depth-0 rows), charter "Messages help". Root `pull`, `emerge -pv --update
    @world` (no `--deep`), default solver: the skip WARNING lists the same recorded atoms as `-uD`. The shared
    `p569virt-1` is there for its `:0/5.42=` binding, which a rebuild mends, but not for the `=p569prov-5.42*`
    arm of its `||` menu (the other arm needs no moved package, so the menu holds nothing back): only
    `p573virt` records that atom. Before #846 the arm row of `p569virt-1` was listed at depth 0 only
    (`LLM/evidence/02.844/before/`). The one action names `p573virt`, never `p569virt`, and the plan lists
    `p569pull-1` and no provider or `p569core` row.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): the providers move; `p573virt-1` is named."""
    env = _root_766(fixture_env, tmp_path, "pull")
    run = subprocess.run([str(emerge_binary), "--pretend", "--verbose", "--update", "--getbinpkg=n", "@world"],
                         capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    # #1472: `p573virt-1` cannot follow and nothing needs it; `p569virt-1` follows.
    _assert_left_behind(run.stdout)
    assert "--unmerge" not in run.stdout, run.stdout
    built = _built_838(run)
    assert {"dev-libs/p569pull-2", "dev-libs/p569virt-1", "dev-libs/p569core-1.0"} <= built, built


# --- backlog #844: a blocker that unmerges a package leaves no installed consumer unmet ------------
#
# Expected text: charter property 1 (every kept package has its dependencies) and the owner rule of
# 2026-11-29 (the end state of a plan is consistent). When a blocker unmerges `p569prov-5.42` and the
# installed consumers `p573virt-1` / `p569virt-1` still need it: a consumer a `--depclean` removes
# anyway is unmerged in the same run, before what it needs; one it keeps makes the plan take the
# blocker owner's older version, else refuse in the form of the hold message (#847). Portage's
# own plan for `blk` unmerges the provider only and leaves both consumers unmet (it differs on
# purpose). Health: `health_checker.py --vdb` on the `--json` plan has no new failure.

_DEPTH_844 = [pytest.param(["--update"], id="u"), pytest.param(["--update", "--deep"], id="uD")]


def _run_844(emerge_binary, fixture_env, tmp_path, solver, root, depth):
    env = _root_766(fixture_env, tmp_path, root)
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend", "--verbose",
            *depth, "--newuse", "--getbinpkg=n", "@world"]
    return subprocess.run(argv, capture_output=True, text=True, check=False, env=env)


def _plan_rows_844(stdout):
    """`(kind, cpv)` of each merge-list row, in order: `ebuild` rows and `uninstall` rows."""
    return [(m.group(1), m.group(2)) for line in stdout.splitlines()
            if (m := re.match(r"\[(ebuild|uninstall)[^\]]*\] (\S+?)(?::\S+)?(?:::\S+)?(?: \[.*?\])? to ", line))]


@pytest.mark.parametrize("depth", _DEPTH_844)
@pytest.mark.parametrize("solver", _SOLVERS_766)
@pytest.mark.parametrize("root,owner", [("blk", "p838blk-2"), ("b44", "p844blk-1")])
def test_844_a_consumer_a_depclean_removes_is_unmerged_before_what_it_needs(
        emerge_binary, fixture_env, tmp_path, solver, root, owner, depth):
    """Backlog #844, charter property 1 and the owner rule of 2026-11-29. Roots `blk` and `b44`: the
    world package's blocker `!<p569prov-5.44` unmerges `p569prov-5.42`; `p573virt-1` and `p569virt-1`
    need it and are outside the world, so a `--depclean` removes them. Both solvers unmerge them in
    the same run, each before the row of what it needs, rc 0, at `-u` and `-uD`."""
    run = _run_844(emerge_binary, fixture_env, tmp_path, solver, root, depth)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = _plan_rows_844(run.stdout)
    uninstalls = [cpv for kind, cpv in rows if kind == "uninstall"]
    assert sorted(uninstalls) == ["dev-libs/p569prov-5.42", "dev-libs/p569virt-1", "dev-libs/p573virt-1"], rows
    assert uninstalls[-1] == "dev-libs/p569prov-5.42", rows
    assert ("ebuild", f"dev-libs/{owner}") in rows, rows
    assert "3 uninstalls" in run.stdout, run.stdout


@pytest.mark.parametrize("depth", _DEPTH_844)
@pytest.mark.parametrize("solver", _SOLVERS_766)
@pytest.mark.parametrize("root", ["blkw", "blkb"])
def test_844_a_kept_consumer_makes_the_plan_take_the_owners_older_version(
        emerge_binary, fixture_env, tmp_path, solver, root, depth):
    """Backlog #844, owner rule of 2026-11-29. Roots `blkw` (the consumer is in the world) and `blkb`
    (a world package needs it at build time): a `--depclean` keeps `p573virt-1`, so the provider
    stays. `p838blk` has an older version without the blocker: both solvers plan `p838blk-1` and
    unmerge nothing, rc 0."""
    run = _run_844(emerge_binary, fixture_env, tmp_path, solver, root, depth)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = _plan_rows_844(run.stdout)
    assert ("ebuild", "dev-libs/p838blk-1") in rows, rows
    assert not [r for r in rows if r[0] == "uninstall"], rows
    assert "p838blk-2" not in run.stdout, run.stdout


@pytest.mark.parametrize("depth", _DEPTH_844)
@pytest.mark.parametrize("solver", _SOLVERS_766)
@pytest.mark.parametrize("root", ["b44w", "b44b"])
def test_844_a_kept_consumer_with_no_older_owner_is_refused_naming_the_action(
        emerge_binary, fixture_env, tmp_path, solver, root, depth):
    """Backlog #844 and #852, owner rule of 2026-11-29. Roots `b44w` and `b44b`: the blocker owner has
    one version only and a `--depclean` keeps `p573virt-1`, so the plan is refused (rc 1) by its
    unresolved `[blocks B]` row and Portage's own error block. No second message repeats the refusal
    (charter "Messages help": one reason, said once); the fast plan has no block rows and names the
    consumer and the action (`test_845_the_fast_plan_refuses_a_kept_consumer_with_no_older_owner`)."""
    run = _run_844(emerge_binary, fixture_env, tmp_path, solver, root, depth)
    assert run.returncode == 1, (run.stdout, run.stderr)
    assert "[blocks B" in run.stdout, run.stdout
    assert "Cannot install" not in run.stderr and "Unmerge" not in run.stderr, run.stderr
    assert not [r for r in _plan_rows_844(run.stdout) if r[0] == "uninstall"], run.stdout


# --- backlog #845, #849: the blocker rule on the fast plan, judged by the health checker ----------
# Expected behaviour: charter property 1 and the owner rule of 2026-11-29 (the end state of a plan is
# consistent). `health_checker.py --vdb` runs on the `-v --json` plan of each planner (the two
# solvers and `mrg --plan-world`) over the roots of `LLM/evidence/02.838/mkroots.sh` and
# `LLM/evidence/02.844/mkroots.sh`; a refused plan is judged consistent. Captures: `LLM/evidence/02.845/`.

_BLOCKER_ROOTS_845 = [
    # (root, exit code of the resolvers, exit code of the fast plan)
    pytest.param("blk", 0, 0, id="blk-removable-consumers-unmerged"),
    pytest.param("b44", 0, 0, id="b44-single-owner-removable-consumers"),
    pytest.param("blkw", 0, 0, id="blkw-world-consumer-older-owner"),
    pytest.param("blkb", 0, 0, id="blkb-build-edge-consumer-older-owner"),
    pytest.param("b44w", 1, 1, id="b44w-world-consumer-refused"),
    # The live overlay drops p844bd's build-time need for p573virt, so the
    # fast plan no longer refuses (same class as the p844 pin). The
    # resolvers still read the consumer side from the recorded vdb
    # (residue #958), so they keep refusing; the fast plan's health check
    # below still proves the plan is clean.
    pytest.param("b44b", 1, 0, id="b44b-build-edge-consumer-fast-plan-allowed"),
    pytest.param("old", 1, 1, id="old-blocker-matches-a-planned-row"),
    pytest.param("oldc", 0, 0, id="oldc-provider-held-owner-installs"),
]


@pytest.mark.parametrize("root, rc, fast_rc", _BLOCKER_ROOTS_845)
def test_849_the_health_checker_finds_no_unmet_dependency_on_the_blocker_roots(
        mrg_binary, emerge_binary, fixture_env, tmp_path, root, rc, fast_rc):
    """Backlog #849 and #845, charter property 1 verified by a program. On every root where a
    blocker meets an installed consumer, each planner either refuses (exit 1) or plans something
    `health_checker.py --vdb` finds no new failure in. Before #845 the fast plan listed the owner
    next to the provider it blocks on `blk`, `b44`, `blkw`, `blkb` and `old` (a new `blocker`
    failure); the solvers were fixed by #844.
    #1472 (owner, 2026-12-28; a package no set needs holds nothing): on `oldc` the consumer is listed in @world."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, root, kept=root == "oldc"):
        want = fast_rc if label == "fast" else rc
        assert text.returncode == want, (root, label, text.stdout, text.stderr)
        if want:
            if label == "fast":
                assert text.stdout == "" and "!!! Cannot install" in text.stderr, (text.stdout, text.stderr)
            continue
        assert _new_failures_838(js, vdb) == [], (root, label)


def test_845_the_fast_plan_unmerges_the_consumers_a_depclean_removes_before_what_they_need(
        mrg_binary, fixture_env, tmp_path):
    """Backlog #845, owner rule of 2026-11-29. Root `blk`: `p838blk-2` blocks `p569prov-5.42`,
    `p573virt-1` and `p569virt-1` need it and a depclean removes both, so the plan lists three
    `[uninstall     ]` rows after the builds, the provider last; the `--json` plan carries them as
    `uninstall` entries and no longer keeps them."""
    env = _root_766(fixture_env, tmp_path, "blk")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    rows = [line for line in run.stdout.splitlines() if "uninstall" in line]
    assert sorted(rows) == [
        "[uninstall     ] dev-libs/p569prov-5.42:0",
        "[uninstall     ] dev-libs/p569virt-1:0",
        "[uninstall     ] dev-libs/p573virt-1:0",
    ], run.stdout
    assert rows[-1].endswith("p569prov-5.42:0"), rows
    assert run.stdout.splitlines()[-3:] == rows, run.stdout
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                        capture_output=True, text=True, env=env, check=False)
    doc = hc.parse_json_output(js.stdout)
    gone = sorted(e["package"] for e in doc["entries"] if e["outcome"] == "uninstall")
    assert gone == ["p569prov", "p569virt", "p573virt"], gone
    assert not [k for k in doc["kept"] if k["package"] in gone], doc["kept"]


def test_845_the_fast_plan_takes_the_older_owner_for_a_kept_consumer(mrg_binary, fixture_env, tmp_path):
    """Backlog #845. Root `blkw`: a depclean keeps `p573virt-1` (it is in the world), so the plan
    moves `p838blk` to its older `-1`, which has no blocker, and unmerges nothing."""
    env = _root_766(fixture_env, tmp_path, "blkw")
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "[ebuild  N     ] dev-libs/p838blk-1:0" in run.stdout, run.stdout
    assert "p838blk-2" not in run.stdout and "uninstall" not in run.stdout, run.stdout


def test_845_the_fast_plan_refuses_a_kept_consumer_with_no_older_owner(mrg_binary, fixture_env, tmp_path):
    """Backlog #845. Root `b44w`: `p844blk` has one version and a depclean keeps `p573virt-1`: exit 1,
    no rows, and the message names the owner, the provider, the consumer and the one action."""
    env = _root_766(fixture_env, tmp_path, "b44w")
    run = subprocess.run([str(mrg_binary), "--plan-world"], capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 1 and run.stdout == "", (run.stdout, run.stderr)
    for text in ("Cannot install dev-libs/p844blk-1", "dev-libs/p569prov-5.42", "dev-libs/p573virt-1",
                 "Unmerge dev-libs/p573virt-1 to allow the move, or drop dev-libs/p844blk from the request."):
        assert text in run.stderr, run.stderr


# --- backlog #848: the older-owner retry through a `||` and through a plain dependency -------------
# Expected behaviour: charter property 1 and the owner rule of 2026-11-29 (a kept consumer is never
# left unmet: take another owner version or `||` arm, else refuse), judged by `health_checker.py --vdb`.
# Roots (`LLM/evidence/02.845/mkroots.sh`, fixtures `p848*`): the blocker owner is the first arm of a `||`
# (`or848`: consumer in the world; `or848r`: consumer outside it) or only a dependency of a world
# package (`dp848`: older `p848own-1` has no blocker; `dpx848`: the dependent needs `>=p848own-2`;
# `dpr848`: consumer outside the world).

@pytest.mark.parametrize("root, rc, built, not_built, uninstalls", [
    pytest.param("or848", 0, "p848alt-1", "p848blk-1", 0, id="or-second-arm-replaces-the-owner"),
    pytest.param("or848r", 0, "p848alt-1", "p848blk-1", 0, id="or-arm-without-unmerges-wins"),
    pytest.param("dp848", 0, "p848own-1", "p848own-2", 0, id="dependency-owner-older-version"),
    pytest.param("dpx848", 1, None, None, 0, id="dependency-owner-no-older-version-refused"),
    pytest.param("dpr848", 0, "p848own-2", "p848own-1", 3, id="dependency-owner-removable-consumers"),
])
def test_848_the_older_owner_retry_follows_an_or_arm_and_a_dependency_owner(
        mrg_binary, emerge_binary, fixture_env, tmp_path, root, rc, built, not_built, uninstalls):
    """Backlog #848. All three planners agree on every root: the first arm of a `||` whose owner
    blocks a provider a kept consumer needs gives way to the second arm (pubgrub used to plan the
    dependent with no arm at all when every version of the first arm was masked); an owner reached
    only as a dependency moves to its older version, or the plan is refused when the dependent needs
    the newer one; a consumer outside the world is unmerged instead. When the first arm would unmerge
    consumers a depclean removes (`or848r`) and the second arm unmerges nothing, the second arm wins
    (charter property 3, owner decision 2026-11-29); a dependency-only owner keeps its newest version.
    No new health failure."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, root):
        assert text.returncode == rc, (label, text.stdout, text.stderr)
        if rc:
            assert label == "fast" and text.stdout == "" or "[blocks" in text.stdout, (label, text.stdout)
            continue
        names = {c.split("/")[-1] for c in _built_838(text)}
        assert built in {n.split(":")[0] for n in names}, (label, names)
        assert not_built not in {n.split(":")[0] for n in names}, (label, names)
        assert len([line for line in text.stdout.splitlines() if line.startswith("[uninstall")]) == uninstalls, \
            (label, text.stdout)
        assert _new_failures_838(js, vdb) == [], (root, label)


def test_852_several_kept_consumers_are_named_in_one_message_and_none_under_a_block(
        mrg_binary, emerge_binary, fixture_env, tmp_path):
    """Backlog #852, charter "Messages help" and property 5. Root `m852`: the blocker owner `p844blk-1`
    would unmerge `p569prov-5.42`, which two installed packages the world keeps still need. The two
    solvers refuse through the unresolved `[blocks B]` row and print no extra message (it would repeat
    the block once per consumer: ten times for `emerge -p sys-apps/systemd-utils` on a real tree). The
    fast plan has no block rows: it prints one message naming both consumers, the provider once and
    one action line."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, "m852"):
        assert text.returncode == 1, (label, text.stdout, text.stderr)
        if label != "fast":
            assert "[blocks B" in text.stdout, (label, text.stdout)
            assert "Cannot install" not in text.stderr and "Unmerge" not in text.stderr, (label, text.stderr)
            continue
        assert text.stdout == "", text.stdout
        assert text.stderr.count("Cannot install") == 1, text.stderr
        assert text.stderr.count("dev-libs/p569prov-5.42") == 1, text.stderr
        assert text.stderr.count("Unmerge") == 1, text.stderr
        for consumer in ("dev-libs/p573virt-1", "dev-libs/p852c-1"):
            assert consumer in text.stderr, text.stderr


@pytest.mark.parametrize("root, uninstalled, upgraded", [
    pytest.param("i850r", True, True, id="holder-a-depclean-removes-is-unmerged"),
    pytest.param("i850", False, False, id="holder-a-depclean-keeps-the-row-takes-the-older-version"),
])
def test_850_every_planner_checks_blockers_recorded_by_installed_packages(
        mrg_binary, emerge_binary, fixture_env, tmp_path, root, uninstalled, upgraded):
    """Backlog #850, #854, #855, charter property 1 and the owner rule of 2026-11-29. The installed
    `p850inst-1` records `!>=p850tgt-2` and the world upgrades `p850tgt` to 2. Root `i850r`: a depclean
    removes `p850inst`, so every planner unmerges it in the same plan. Root `i850`: the world keeps it, so
    every planner stays at the older version of the row (the installed `p850tgt-1`, which holds no
    blocker) and none leaves a new `health_checker.py --vdb` failure. Before: the fast plan listed
    `p850tgt-2` beside the installed holder on both roots (#850), pubgrub did the same on `i850r` (#854)
    and both solvers refused `i850` where the fast plan took the older version (#855)."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, root):
        assert text.returncode == 0, (label, text.stdout, text.stderr)
        built = {n.split(":")[0] for n in {c.split("/")[-1] for c in _built_838(text)}}
        assert ("p850tgt-2" in built) == upgraded, (label, text.stdout)
        rows = [line for line in text.stdout.splitlines() if line.startswith("[uninstall")]
        assert (len(rows) == 1 and "p850inst-1" in rows[0]) == uninstalled, (label, text.stdout)
        assert _new_failures_838(js, vdb) == [], (root, label)


@pytest.mark.parametrize("root, rc, built, uninstalled, message", [
    pytest.param("k856", 0, False, False, "", id="world-keeps-the-target-owner-takes-the-older-version"),
    pytest.param("k856r", 0, True, True, "", id="depclean-removes-the-target-it-is-unmerged"),
    pytest.param("k856n", 1, False, False, "p856solo-1", id="owner-with-one-version-is-refused"),
    pytest.param("h855", 1, False, False, "p855only-1", id="holder-blocks-the-only-version-is-refused"),
])
def test_856_a_planned_row_and_an_installed_package_a_depclean_keeps_never_meet(
        mrg_binary, emerge_binary, fixture_env, tmp_path, root, rc, built, uninstalled, message):
    """Backlog #855, #856, charter property 1 and the owner rule of 2026-11-29: all three planners agree.
    `k856`: the world's `p856own-2` blocks `p856kept`, which the world keeps, so every planner stays at the
    installed `p856own-1`; `k856r`: a depclean removes `p856kept`, so it is unmerged in the plan. With no
    older version (`k856n`, and `h855` where a kept installed holder blocks the only version) the plan is
    refused: the solvers through the unresolved `[blocks B]` row, the fast plan naming the row and the
    action. Before #856 the fast plan unmerged the world's `p856kept` on `k856` and pubgrub did too (the
    default solver refused)."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, root):
        assert text.returncode == rc, (label, text.stdout, text.stderr)
        if rc:
            if label == "fast":
                assert text.stdout == "" and f"Cannot install dev-libs/{message}" in text.stderr, text.stderr
            else:
                assert "[blocks B" in text.stdout, (label, text.stdout)
            continue
        names = {n.split(":")[0] for n in {c.split("/")[-1] for c in _built_838(text)}}
        assert ("p856own-2" in names) == built, (label, text.stdout)
        rows = [line for line in text.stdout.splitlines() if line.startswith("[uninstall")]
        assert (len(rows) == 1 and "p856kept-1" in rows[0]) == uninstalled, (label, text.stdout)
        assert _new_failures_838(js, vdb) == [], (root, label)


# --- backlog #1473: the fast plan follows the abandoned rule of charter property 1 ------------------

def _assert_abandoned_1473(stderr, consumer):
    """The fast plan names the package nothing needs and the action."""
    line = f"plan-world: nothing needs dev-libs/{consumer}, so it holds nothing back; emerge --depclean removes it"
    assert line in stderr.splitlines(), stderr
    assert "which the plan keeps" not in stderr, stderr


def _fast_1473(mrg_binary, env):
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    return run


@pytest.mark.parametrize("root, built", [
    pytest.param("a10", "dev-libs/p569prov-5.44", id="recorded-binding"),
    pytest.param("a10pin", "dev-libs/p569prov-5.44", id="recorded-pin"),
    pytest.param("pull", "dev-libs/p569pull-2", id="required-by-a-package"),
    pytest.param("a826only", "dev-libs/p826only-1", id="only-version-needs-the-new-provider"),
    pytest.param("d773", "dev-libs/p569prov-5.44", id="abandoned-by-this-plan"),
])
def test_1473_the_fast_plan_holds_nothing_for_an_abandoned_consumer(mrg_binary, fixture_env, tmp_path, root, built):
    run = _fast_1473(mrg_binary, _root_766(fixture_env, tmp_path, root))
    assert built in _built_838(run), run.stdout
    assert "dev-libs/p573virt-1" not in _built_838(run), run.stdout
    _assert_abandoned_1473(run.stderr, "p573virt")


@pytest.mark.parametrize("root, kept", [
    pytest.param("a10pin", True, id="a10pin-in-world"),
    *(pytest.param(r, "vdb", id=f"{r}-needed-by-a-world-package") for r in ("a10pin", "pull", "use", "dual")),
])
def test_1473_the_fast_plan_still_holds_for_a_consumer_a_depclean_keeps(
        mrg_binary, fixture_env, tmp_path, root, kept):
    env = _root_766(fixture_env, tmp_path, root, kept=kept)
    run = _fast_1473(mrg_binary, env)
    assert "p569prov-5.44" not in "".join(_built_838(run)), run.stdout
    assert "nothing needs" not in run.stderr, run.stderr
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "-v", "--sort", "depend"],
                        capture_output=True, text=True, env=env, check=False)
    assert _new_failures_838(js, tmp_path / "root/var/db/pkg") == []


def test_1478_every_planner_unmerges_a_blocking_holder_the_plan_abandons(
        mrg_binary, emerge_binary, fixture_env, tmp_path):
    """Root `i850d`: only the recorded dependencies of the installed `p850tgt-0` (no ebuild left) name
    `p850inst-1`, whose blocker matches `p850tgt-2`. The upgrade replaces that record, so nothing needs
    `p850inst-1` at the end: every planner takes `p850tgt-2` and unmerges it in the same plan."""
    for label, text, js, vdb in _plans_838(mrg_binary, emerge_binary, fixture_env, tmp_path, "i850d"):
        assert text.returncode == 0, (label, text.stdout, text.stderr)
        assert "dev-libs/p850tgt-2" in _built_838(text), (label, text.stdout)
        rows = [line for line in text.stdout.splitlines() if line.startswith("[uninstall")]
        assert len(rows) == 1 and "p850inst-1" in rows[0], (label, text.stdout)
        assert _new_failures_838(js, vdb) == [], label


@pytest.mark.parametrize(("name", "kept", "consumer", "puller"), [
    pytest.param("pull", True, "p573virt-1", "p569pull-1", id="pull"),
    pytest.param("use", True, "p573virt-1", "p838use-1", id="use"),
    pytest.param("dual", True, "p838dual-1", "p569pull-1", id="dual"),
    pytest.param("a10", True, "p573virt-1", None, id="a10"),
    pytest.param("vpin", True, "p573virt-1", None, id="pin-in-world"),
    pytest.param("vpin", "vdb", "p573virt-1", None, id="pin-outside-walk"),
    pytest.param("vpingone", True, "p766gone-1", None, id="pin-no-ebuild"),
])
def test_1479_the_fast_plan_holds_and_names_every_consumer(mrg_binary, fixture_env, tmp_path, name, kept, consumer, puller):
    """Backlog #1479, charter property 1. `mrg --plan-world` keeps `p569prov` at 5.42 for a kept
    consumer whose pin the upgrade would break, moves the package that asked for 5.44 to its older
    version, and names the consumer."""
    env = _root_766(fixture_env, tmp_path, name, kept=kept)
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "p569prov-5.44" not in run.stdout, run.stdout
    if puller:
        assert f"] dev-libs/{puller}:0" in run.stdout, run.stdout
    assert re.search(r"plan-world: dev-libs/p569prov:0 stays at 5\.42, not 5\.44: .*"
                     rf"dev-libs/{consumer}\b.*which the plan keeps", run.stderr), run.stderr
    assert "stale slot-operator binding" not in run.stderr, run.stderr
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                        capture_output=True, text=True, env=env, check=False)
    assert js.returncode == 0, (js.stdout, js.stderr)
    doc = hc.parse_json_output(js.stdout)
    found = [f for f in hc.check_document(doc, tmp_path / "root/var/db/pkg") if f.is_failure and not f.pre_existing]
    assert not found, found


@pytest.mark.parametrize(("name", "consumer"), [("vpin", "p573virt"), ("vpingoneout", "p766gone")])
def test_1479_an_abandoned_pin_consumer_holds_nothing(mrg_binary, fixture_env, tmp_path, name, consumer):
    """Backlog #1479 keeps #1473: with no set needing the consumer, the fast plan takes `p569prov-5.44`
    and names the consumer a depclean removes. #1484: it recorded no `:=` binding, so no line says
    one is stale, with an ebuild left (`vpin`) or without one."""
    env = _root_766(fixture_env, tmp_path, name)
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "p569prov-5.44" in run.stdout, run.stdout
    assert f"nothing needs dev-libs/{consumer}, so it holds nothing back" in run.stderr, run.stderr
    assert "stale slot-operator binding" not in run.stderr, run.stderr


@pytest.mark.parametrize("root", ["a10", "a10pin", "d773"])
def test_1484_an_abandoned_stale_binding_is_still_reported(mrg_binary, fixture_env, tmp_path, root):
    """Backlog #1484. The consumer recorded `p569prov:0/5.42=`, alone (`a10`) or beside a version
    pin: the binding is stale and stays named."""
    run = _fast_1473(mrg_binary, _root_766(fixture_env, tmp_path, root))
    assert "plan-world: 1 stale slot-operator binding(s) not rebuilt: dev-libs/p573virt (" in run.stderr, run.stderr


@pytest.mark.parametrize(("name", "kept", "consumer"), [
    pytest.param("vor", "vdb", "p573virt", id="outside-walk"),
    pytest.param("vorw", False, "p698rebuild", id="in-world"),
    pytest.param("vorold", "vdb", "p573virt", id="beside-an-old-stale-binding"),
])
def test_1485_another_or_branch_still_met_holds_nothing(mrg_binary, fixture_env, tmp_path, name, kept, consumer):
    """Backlog #1485, charter properties 1 and 3. The consumer recorded
    `|| ( =p569prov-5.42* =p838b-1* )` and `p838b-1` stays installed, so the record is still met once
    `p569prov` moves: the fast plan takes 5.44, holds nothing and leaves the consumer alone."""
    env = _root_766(fixture_env, tmp_path, name, kept=kept)
    run = subprocess.run([str(mrg_binary), "--plan-world", "--sort", "depend"],
                         capture_output=True, text=True, env=env, check=False)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert "p569prov-5.44" in run.stdout, (run.stdout, run.stderr)
    assert "which the plan keeps" not in run.stderr, run.stderr
    assert consumer not in run.stdout, run.stdout


@pytest.mark.parametrize(("name", "held"), [
    pytest.param("gonew", ["p569prov:0 stays at 5\\.42, not 5\\.44"], id="binding"),
    pytest.param("gonedual", ["p569prov:0 stays at 5\\.42, not 5\\.44", "p838b:0 stays at 1, not 2"],
                 id="pin-and-binding"),
])
def test_1483_a_binding_without_an_ebuild_holds_the_provider(mrg_binary, fixture_env, tmp_path, name, held):
    """Backlog #1483, charter property 1. The world's `p766gone-1` recorded a `:=` binding and has no
    ebuild left, so it cannot be rebuilt: the fast plan keeps that provider, as both solvers do, and
    names it. A version pin it records on another provider holds that one too."""
    env = _root_766(fixture_env, tmp_path, name)
    run = _fast_1473(mrg_binary, env)
    assert "p569prov-5.44" not in run.stdout and "p838b-2" not in run.stdout, (run.stdout, run.stderr)
    for line in held:
        assert re.search(rf"plan-world: dev-libs/{line}: .*dev-libs/p766gone-1, which the plan keeps",
                         run.stderr), run.stderr
    assert "stale slot-operator binding" not in run.stderr, run.stderr
    js = subprocess.run([str(mrg_binary), "--plan-world", "--json", "--sort", "depend"],
                        capture_output=True, text=True, env=env, check=False)
    assert _new_failures_838(js, tmp_path / "root/var/db/pkg") == []
