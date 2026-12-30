"""Charter property 1: a provider the plan keeps below its newest version for an installed
consumer is named together with that consumer, on both solvers. Only notes are pinned here
besides the rows that show what was held."""

import subprocess

import pytest
from test_plan_world import _root_766, _rows_826

_HEADER = "installed package cannot follow them:"


def _emerge(emerge_binary, env, solver, *args):
    argv = [str(emerge_binary), *(["--solver=pubgrub"] if solver else []), "--pretend",
            "--getbinpkg=n", *args, "@world"]
    run = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, (run.stdout, run.stderr)
    return run.stdout


@pytest.mark.parametrize("root", ["a826mix", "use"])
def test_1477_a_shallow_update_names_the_consumer_of_a_provider_it_does_not_walk(
        emerge_binary, fixture_env, tmp_path, root):
    """`-u` without `--deep`: a world package's update needs `p569prov-5.44`, `p573virt-1`
    cannot follow. The update is missed and the provider stays; both are said."""
    env = _root_766(fixture_env, tmp_path, root, kept=True)
    out = _emerge(emerge_binary, env, "", "--update")
    assert "p569prov-5.44" not in _rows_826(out), out
    assert out.count(_HEADER) == 1, out
    assert out.count("\n  not merged: 5.44 (dev-libs/p573virt-1 needs =dev-libs/p569prov-5.42*)\n") == 1, out
    assert "To let it move: emerge --unmerge dev-libs/p573virt\n" in out, out


@pytest.mark.parametrize("root", ["i1477", "i1477w"])
def test_1477_pubgrub_names_the_consumer_that_accepts_only_an_intermediate_version(
        emerge_binary, fixture_env, tmp_path, root):
    """`p1477user-1` needs `<p1477prov-3`: the provider moves from 1 to 2, and 3 is held."""
    env = _root_766(fixture_env, tmp_path, root)
    out = _emerge(emerge_binary, env, "pubgrub", "--update", "--deep")
    assert "p1477prov-2 [1]" in _rows_826(out), out
    assert "p1477prov-3" not in _rows_826(out), out
    assert out.count("\n  not merged: 3 (dev-libs/p1477user-1 needs <dev-libs/p1477prov-3)\n") == 1, out
    assert "To let it move: emerge --unmerge dev-libs/p1477user\n" in out, out


@pytest.mark.parametrize("solver", ["", "pubgrub"], ids=["default", "pubgrub"])
def test_1487_a_shallow_update_takes_the_intermediate_version_the_consumer_accepts(
        emerge_binary, fixture_env, tmp_path, solver):
    """`-u` without `--deep`, provider and consumer in @world: both solvers move the provider
    to 2, the newest version `p1477user-1` accepts, and name the consumer that holds 3."""
    env = _root_766(fixture_env, tmp_path, "i1477w")
    out = _emerge(emerge_binary, env, solver, "--update")
    assert "p1477prov-2 [1]" in _rows_826(out), out
    assert "p1477prov-3" not in _rows_826(out), out
    assert out.count(_HEADER) == 1, out
    assert out.count("\n  not merged: 3 (dev-libs/p1477user-1 needs <dev-libs/p1477prov-3)\n") == 1, out
    assert "To let it move: emerge --unmerge dev-libs/p1477user\n" in out, out


@pytest.mark.parametrize("args", [("--update",), ("--update", "--deep")], ids=["u", "uD"])
@pytest.mark.parametrize("root", ["prov", "r698", "outr"])
def test_1477_no_consumer_is_named_where_nothing_is_held(
        emerge_binary, fixture_env, tmp_path, root, args):
    """Every consumer on these roots can follow (or there is none): no hold note. The pubgrub
    half of this is `test_pubgrub_names_no_consumer_for_a_provider_nothing_holds`."""
    env = _root_766(fixture_env, tmp_path, root, kept=True)
    out = _emerge(emerge_binary, env, "", *args)
    assert _HEADER not in out, out


@pytest.mark.parametrize("solver", ["", "pubgrub"], ids=["default", "pubgrub"])
def test_1477_a_provider_nothing_asks_to_move_gets_no_note(
        emerge_binary, fixture_env, tmp_path, solver):
    """`-u` without `--deep` and only the consumer in @world: nothing asks for the provider."""
    env = _root_766(fixture_env, tmp_path, "i1477")
    out = _emerge(emerge_binary, env, solver, "--update")
    assert _HEADER not in out, out


def test_1488_the_skip_warning_names_every_consumer_of_the_held_provider(
        emerge_binary, fixture_env, tmp_path):
    """`-u` without `--deep`: `p569virt-1` and `p838dual-1` both pin `p569prov` 5.42, and only
    the first is a parent in the walk. Both are named."""
    env = _root_766(fixture_env, tmp_path, "dual", kept=True)
    out = _emerge(emerge_binary, env, "", "--update")
    assert "p569prov-5.44" not in _rows_826(out), out
    block = (f"dev-libs/p569prov:0 for {env['ROOT']}/\n"
             "\n"
             "  dev-libs/p569prov-5.44:0/5.44 (ebuild)\n"
             "    needs: dev-libs/p569prov:0/5.42=\n"
             "    by:    dev-libs/p569virt-1 (installed)\n"
             "    needs: =dev-libs/p569prov-5.42*\n"
             "    by:    dev-libs/p838dual-1 (installed)\n"
             "\n")
    assert block in out, out


def test_1486_a_deep_update_names_the_consumer_of_a_provider_that_is_not_in_world(
        emerge_binary, fixture_env, tmp_path):
    """`p1477user-1` needs `<p1477prov-3`: the provider moves from 1 to 2, and 3 is held."""
    env = _root_766(fixture_env, tmp_path, "i1477")
    out = _emerge(emerge_binary, env, "", "--update", "--deep")
    assert "p1477prov-2 [1]" in _rows_826(out), out
    assert "p1477prov-3" not in _rows_826(out), out
    assert out.count(_HEADER) == 1, out
    assert out.count("\n  not merged: 3 (dev-libs/p1477user-1 needs <dev-libs/p1477prov-3)\n") == 1, out
    assert "To let it move: emerge --unmerge dev-libs/p1477user\n" in out, out
