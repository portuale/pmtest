"""Charter property 1: `mrg --check-world` must notice damage to the tree.

`differential-test-bed/compare/check-world-mutants.py` breaks a copy of the
fixture tree one way at a time and requires the check to report it. The
expected findings come from the mutation itself (a change that removes the
only satisfying version must give NO MATCH), never from Portage.
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
SCRIPT = ROOT / "differential-test-bed/compare/check-world-mutants.py"


def load():
    spec = importlib.util.spec_from_file_location("check_world_mutants", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_mutant_is_killed_and_the_control_changes_nothing(mrg_binary, tmp_path):
    cwm = load()
    results, ok = cwm.run(FIXTURES, [str(mrg_binary)], tmp_path)
    assert ok, [r for r in results if not r["good"]]
    assert [r["operator"] for r in results] == [
        "mask_best", "drop_keyword", "raise_bound", "remove_package", "unreadable", "harmless"]
    assert all(r["changed"] for r in results), results


def test_the_clean_copy_gives_the_result_of_the_original_tree(mrg_binary, tmp_path):
    cwm = load()
    first = cwm.check(FIXTURES, [str(mrg_binary)])
    copy = cwm.copy_tree(FIXTURES, tmp_path / "copy")
    assert cwm.check(copy, [str(mrg_binary)]) == first
    assert first[0] == 0 and first[2]["unsatisfiable"] == 0


def test_a_mutation_that_changes_nothing_is_an_error_not_a_kill(mrg_binary, tmp_path):
    cwm = load()
    noop = cwm.Operator("noop", "dev-libs/newpkg", lambda tree: None)
    results, ok = cwm.run(FIXTURES, [str(mrg_binary)], tmp_path, [noop])
    assert not ok and results[0]["changed"] == [] and not results[0]["good"]


def test_volatile_lock_names_are_not_tree_content(tmp_path):
    """#754: `var/db/.pkg.portage_lockfile` (and its `.hardlock-<pid>`
    sibling) flickers whenever any concurrent `emerge` holds the vdb lock —
    Portage `locks.py` unlinks on release, as does portuale's `VdbLock` — so
    between the harness's two `copy_tree` calls one side can hold it and the
    other not. The harness must not report it as changed. Grounded in the S0
    hammer log: `emerge -p` x200 against a scratch tree gave 1/50 `+` then
    2/100 `-`, and 0/50 with the hammer stopped."""
    cwm = load()
    old, new = tmp_path / "old", tmp_path / "new"
    for root in (old, new):
        (root / "var/db").mkdir(parents=True)
        (root / "var/db/keep").write_text("x\n")
    (new / "var/db/.pkg.portage_lockfile").write_text("")
    (new / "var/db/.pkg.portage_lockfile.hardlock-1234").write_text("")
    (new / "var/db/real-change").write_text("new\n")
    assert cwm.changed(cwm.snapshot(old), cwm.snapshot(new)) == ["+ var/db/real-change"]
    # `copy_tree` skips them too: the S0.1 load run crashed mid-copy
    # (`shutil.Error`) when the lock vanished between listing and copy.
    # (The symlink keeps `copy_tree`'s link-preservation assertion meaningful.)
    for root in (old, new):
        (root / "lnk").symlink_to("var/db/keep")
    copy = cwm.copy_tree(new, tmp_path / "copy")
    assert not (copy / "var/db/.pkg.portage_lockfile").exists()
    assert not (copy / "var/db/.pkg.portage_lockfile.hardlock-1234").exists()
    assert cwm.changed(cwm.snapshot(old), cwm.snapshot(copy)) == ["+ var/db/real-change"]


def test_a_mutant_the_check_does_not_report_survives(mrg_binary, tmp_path):
    """A real change the check cannot see (a comment in an ebuild, cache
    untouched is still read) is reported as surviving, so exit code 1."""
    cwm = load()

    def comment_only(tree):
        p = tree / "etc/portage/package.mask"
        p.write_text(p.read_text() + "\n# nothing\n")

    survivor = cwm.Operator("survivor", "dev-libs/newpkg", comment_only)
    results, ok = cwm.run(FIXTURES, [str(mrg_binary)], tmp_path, [survivor])
    assert not ok and results[0]["changed"] and not results[0]["good"]


def test_a_source_change_after_the_base_copy_reaches_no_mutant(mrg_binary, tmp_path, monkeypatch):
    """A writer on the shared tree after the harness's own copy must not show
    up as a mutant's change (charter property 1: only the mutation may make a
    finding; a foreign change would mask or invent one, #984).

    `copy_tree` is wrapped so that every copy is followed by an append to the
    source tree's `var/cache/edb/mtimedb` — a stand-in for the suite seeding
    that file while another test's mutants are being compared.
    """
    cwm = load()
    src = cwm.copy_tree(FIXTURES, tmp_path / "src")
    real_copy = cwm.copy_tree

    def copy_then_touch(a, b):
        out = real_copy(a, b)
        edb = src / "var/cache/edb"
        edb.mkdir(parents=True, exist_ok=True)
        with open(edb / "mtimedb", "a") as f:
            f.write("\n")            # a concurrent writer on the shared tree
        return out

    monkeypatch.setattr(cwm, "copy_tree", copy_then_touch)
    noop = cwm.Operator("noop", "dev-libs/newpkg", lambda tree: None)
    results, ok = cwm.run(src, [str(mrg_binary)], tmp_path / "work", [noop])
    assert results[0]["changed"] == []


def test_no_copy_is_left_behind_on_error(mrg_binary, tmp_path, monkeypatch):
    """A `CheckError` from a later step must not leave a copy in `work`: the
    caller owns `work` and deletes it whole, so a copy there outlives the run
    and the disk use of one more full tree. The harness may fail, but it must
    not leave a copy behind.
    """
    cwm = load()
    real_check, calls = cwm.check, []

    def second_check_differs(tree, mrg):
        calls.append(tree)
        result = real_check(tree, mrg)
        return result if len(calls) == 1 else (result[0], result[1], {**result[2], "x": 1})

    monkeypatch.setattr(cwm, "check", second_check_differs)
    with pytest.raises(cwm.CheckError):
        cwm.run(FIXTURES, [str(mrg_binary)], tmp_path / "work")
    assert list((tmp_path / "work").iterdir()) == []


def test_a_copy_that_fails_halfway_is_swept(tmp_path, monkeypatch):
    """A copy that dies after creating part of its destination must not leave
    that part in `work`; the destination is recorded before the copy, so the
    sweep removes an aborted `base` too. An entry the caller put in `work` is
    not the harness's to delete and survives.
    """
    cwm = load()
    src = cwm.copy_tree(FIXTURES, tmp_path / "src")
    work = tmp_path / "work"
    (work / "mine").mkdir(parents=True)          # the caller's own entry

    def fail_halfway(a, b):
        Path(b, "half").mkdir(parents=True)
        raise cwm.CheckError("the copy lost the symlinks of the tree")

    monkeypatch.setattr(cwm, "copy_tree", fail_halfway)
    with pytest.raises(cwm.CheckError):
        cwm.run(src, ["true"], work)
    assert [p.name for p in work.iterdir()] == ["mine"]
