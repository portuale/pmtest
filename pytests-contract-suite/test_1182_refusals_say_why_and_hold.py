"""Backlog #1182: two refusals that stayed silent or could be switched off.

`--json` returned 1 and said nothing about why when the blocker was declared
by an installed package: that blocker has no merge row to sit on.

`PORTUALE_ABORT_PATH=0`, a portuale-only switch that shows the old full list of
an aborted resolve, also let a real run go on: `--jobs` installed a package
without its dependency and returned 0. The switch only changes a preview now.

Temporary roots and a generated repository. The oracle is the exit status, the
JSON document and the installed database.
"""

import json

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge
from test_1176_blockers_stop_a_real_run import APP, _setup, _state


def _json_document(out):
    """The one-line document; `out` also carries stderr."""
    line = next(l for l in out.splitlines() if l.startswith("{"))
    return json.loads(line)


@pytest.mark.parametrize("flags", [[], ["--pretend"]], ids=["run", "pretend"])
def test_json_names_the_blocker_of_an_installed_package(
    emerge_binary, tmp_path, flags
):
    ebuilds = [("app", "1", {}), ("old", "1", {"RDEPEND": "!c/p1176app"})]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["old-1"], ["old"])
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, "--json", *flags, APP)
    assert rc == 1, out
    assert _state(root) == before, out
    assert _json_document(out)["orphan_blockers"] == [
        {
            "owner_category": CATEGORY,
            "owner_package": "p1176old",
            "owner_version": "1",
            "atom": f"!{APP}",
            "strong": False,
            "matched_category": CATEGORY,
            "matched_package": "p1176app",
            "matched_version": "1",
            "unsolvable": True,
        }
    ], out


def test_json_without_such_a_blocker_has_no_such_key(emerge_binary, tmp_path):
    _, env = _setup(emerge_binary, tmp_path, [("app", "1", {})], [])
    rc, out = _emerge(emerge_binary, env, "--json", "--pretend", APP)
    assert rc == 0, out
    assert "orphan_blockers" not in _json_document(out), out


ABORTED = {
    "no_such_package": [
        ("app", "1", {"RDEPEND": "c/p1176lib c/p1176nothere"}),
        ("lib", "1", {}),
    ],
    "no_such_version": [
        ("app", "1", {"RDEPEND": ">=c/p1176lib-2"}),
        ("lib", "1", {}),
    ],
}

RUNS = {
    "plain": [],
    "jobs": ["--jobs=2"],
    "keep_going": ["--keep-going"],
    "fetchonly": ["--fetchonly"],
    "tree": ["--tree"],
    "json": ["--json"],
}


@pytest.mark.parametrize("flags", RUNS)
@pytest.mark.parametrize("case", ABORTED)
def test_the_old_list_switch_does_not_let_a_run_go_on(
    emerge_binary, tmp_path, case, flags
):
    root, env = _setup(emerge_binary, tmp_path, ABORTED[case], [])
    env = dict(env, PORTUALE_ABORT_PATH="0")
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, *RUNS[flags], APP)
    assert rc == 1, out
    assert _state(root) == before, out
    assert not list((tmp_path / "pkgdir").rglob("*.tbz2")), out
    assert "p1176nothere" in out or "p1176lib-2" in out, out


def test_the_old_list_switch_does_not_let_a_build_go_on(emerge_binary, tmp_path):
    """`--buildpkgonly` leaves runtime deps alone, so the dep is build-time."""
    ebuilds = [("app", "1", {"DEPEND": "c/p1176nothere"})]
    _, env = _setup(emerge_binary, tmp_path, ebuilds, [])
    env = dict(env, PORTUALE_ABORT_PATH="0")
    rc, out = _emerge(emerge_binary, env, "--buildpkgonly", APP)
    assert rc == 1, out
    assert not list((tmp_path / "pkgdir").rglob("*.tbz2")), out
    assert "p1176nothere" in out, out


@pytest.mark.parametrize("case", ABORTED)
def test_the_old_list_switch_still_changes_a_preview(emerge_binary, tmp_path, case):
    _, env = _setup(emerge_binary, tmp_path, ABORTED[case], [])
    env = dict(env, PORTUALE_ABORT_PATH="0")
    rc, out = _emerge(emerge_binary, env, "--pretend", APP)
    assert rc == 0, out
    assert "[ebuild" in out, out
