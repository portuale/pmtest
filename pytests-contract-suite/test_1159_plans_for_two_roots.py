"""#1159: a plan for another root keeps the running root healthy too.

Charter properties 1 and 2, in both roots: what a package needs to be built must
be in the running root when its turn comes, and no installed package there may
lose what it needs. Cases reduced from random trees (`random_trees.py --host`)."""

import pytest

import random_trees
from playground_support import Playground


def _plan(tmp_path, emerge_binary, ebuilds, installed, host, *args):
    def full(packages):
        return {f"dev-libs/{pf}": {"EAPI": "8", "SLOT": f"0/{pf[-1]}", **md} for pf, md in packages.items()}

    playground = Playground(
        tmp_path, emerge_binary, ebuilds=full(ebuilds), installed=full(installed), host=full(host),
        world=[f"dev-libs/{pf[0]}" for pf in installed],
    )
    world = playground.host / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text("".join(f"dev-libs/{pf[0]}\n" for pf in host))
    run = playground.run("--pretend", *args)
    rows = [
        (line.split("] ")[1].split()[0].split("/")[1], line.rsplit("/", 1)[1].strip())
        for line in run.out.splitlines() if line.startswith("[ebuild")
    ]
    return run, rows


def test_two_builds_that_disagree_get_the_version_both_accept(emerge_binary, tmp_path):
    """`a` is built with any `e` and with `d`, which needs `<e-2`."""
    ebuilds = {
        "a-1": {}, "a-2": {"DEPEND": "<dev-libs/d-2 dev-libs/e:="},
        "d-1": {"RDEPEND": "<dev-libs/e-2"}, "e-1": {}, "e-2": {},
    }
    run, rows = _plan(tmp_path, emerge_binary, ebuilds, {"a-1": {}}, {}, "-uD", "--with-bdeps=y", "@world")
    assert run.returncode == 0, run.out
    assert rows == [("e-1", "host"), ("d-1", "host"), ("a-2", "root")], run.out


def test_a_build_does_not_break_a_package_of_the_running_root(emerge_binary, tmp_path):
    """`d` needs `>=e-2` to be built, `a` of the running root needs `<e-2`."""
    ebuilds = {"a-1": {"RDEPEND": "<dev-libs/e-2"}, "d-1": {"DEPEND": ">=dev-libs/e-2"}, "e-1": {}, "e-2": {}}
    run, _ = _plan(tmp_path, emerge_binary, ebuilds, {}, {"e-1": {}, "a-1": ebuilds["a-1"]}, "dev-libs/d")
    assert run.returncode == 1, run.out
    assert f"No plan found that keeps dev-libs/a-1 working in {tmp_path}/host" in run.out


def test_a_build_need_that_does_not_exist_is_refused(emerge_binary, tmp_path):
    ebuilds = {"b-1": {"BDEPEND": "dev-libs/c"}, "c-1": {"BDEPEND": ">=dev-libs/e-2"}, "e-1": {}}
    run, _ = _plan(tmp_path, emerge_binary, ebuilds, {"c-1": {}}, {}, "dev-libs/b")
    assert run.returncode == 1, run.out


def test_an_installed_package_does_not_ask_for_what_cannot_be_built(emerge_binary, tmp_path):
    """Installed `b` is not built again, so nothing goes to the running root."""
    ebuilds = {"b-1": {"DEPEND": "dev-libs/c"}, "c-1": {"BDEPEND": ">=dev-libs/e-2"}, "e-1": {}}
    installed = {"b-1": ebuilds["b-1"], "c-1": ebuilds["c-1"]}
    run, rows = _plan(tmp_path, emerge_binary, ebuilds, installed, {}, "-uD", "--with-bdeps=y", "@world")
    assert (run.returncode, rows) == (0, []), run.out


def test_a_package_of_one_root_does_not_free_that_of_the_other(emerge_binary, tmp_path):
    """`c-2` is new in the running root; `a-2` still needs the installed one of
    the target root, which needs `<e-2`."""
    ebuilds = {
        "a-1": {"DEPEND": "dev-libs/c:="}, "a-2": {"RDEPEND": "dev-libs/c >=dev-libs/e-2", "BDEPEND": "dev-libs/c"},
        "c-2": {"RDEPEND": "<dev-libs/e-2"}, "e-1": {}, "e-2": {},
    }
    installed = {"e-1": {}, "c-2": ebuilds["c-2"], "a-1": {}}
    run, rows = _plan(tmp_path, emerge_binary, ebuilds, installed, {"e-1": {}}, "-u", "@world")
    assert ("e-2", "root") not in rows or run.returncode == 1, run.out


@pytest.mark.parametrize("use", [False, True])
@pytest.mark.parametrize("first", range(0, 160, 40))
def test_random_trees_for_two_roots_get_sound_plans(emerge_binary, tmp_path, first, use):
    for seed in range(first, first + 40):
        wrong = random_trees.check(seed, emerge_binary, tmp_path / str(seed), use=use, two_roots=True)
        assert wrong is None, f"case {seed}: {wrong}"
