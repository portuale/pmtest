"""Expectation-free checks on portuale's resolver output
(`docs/second_python_copy_removal.md` §1, §2, §9).

* §1 -- every contract case and every fixture package, re-run with
  `--json`, satisfies `output_invariants.check_json`;
* §2 -- plain, `--tree`, `--quiet` and `--json` describe the same graph,
  and `-v` rows / `Total:` counters are self-consistent;
* §4 -- the resolver dropped no dependency token as unparseable;
* §9 -- the same command gives byte-identical output on repeated runs
  (Rust's per-process hash seed varies, so this catches `HashMap`
  iteration order leaking into output).

Runs are fanned out over a thread pool and reported as one failure per
group, so the whole grid stays a few seconds.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

import output_invariants as inv
from conftest import FIXTURES_ROOT, configroot_updates_dirs, seed_updates_record
from test_emerge_pretend_contract import CASES, case_env

REPO_ROOTS = [FIXTURES_ROOT / r for r in
              ("repo", "overlay", "independentoverlay", "layoutmasteroverlay")]
MODE_FLAGS = {"--tree", "-t", "--json", "--quiet", "-q", "--verbose", "-v"}
WORKERS = max(2, min(16, (os.cpu_count() or 2)))


def _fixture_atoms() -> list[str]:
    atoms = set()
    for root in REPO_ROOTS:
        for ebuild in root.glob("*/*/*.ebuild"):
            atoms.add(f"{ebuild.parent.parent.name}/{ebuild.parent.name}")
    return sorted(atoms)


def _run(emerge, args, env):
    return subprocess.run([str(emerge), *args], capture_output=True, text=True,
                          env=env, check=False)


def _cross_mode_applies(args: list[str]) -> bool:
    # `--circular-deps-report=json` replaces the cycle's merge list with the
    # report document (#507), so there are no rows to compare across modes.
    if any(a.startswith("--circular-deps-report") for a in args) and (
        "--circular-deps-report=json" in args or "json" in args
    ):
        return False
    for a in args:
        if a in MODE_FLAGS or "color" in a or "columns" in a:
            return False
        if a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("tqv"):
            return False
    return True


def _check(emerge, args, env) -> list[str] | None:
    base = [a for a in args if a not in MODE_FLAGS]
    json_run = _run(emerge, [*base, "--json"],
                    {**env, "PORTUALE_REPORT_UNPARSED_DEP_TOKENS": "1"})
    doc = inv.parse_json_stdout(json_run.stdout)
    if doc is None:
        return None  # not a resolver command (or a CLI error): nothing to check
    problems = inv.check_json(doc, FIXTURES_ROOT, REPO_ROOTS, base)
    problems += inv.check_unparsed_dep_tokens(json_run.stderr)
    if _cross_mode_applies(args):
        plain, tree, quiet, verbose = (
            _run(emerge, [*base, *extra], env).stdout
            for extra in ([], ["--tree"], ["--quiet"], ["--verbose"])
        )
        problems += inv.check_cross_mode(plain, tree, quiet, doc, base)
        problems += inv.check_plain_use(verbose) + inv.check_summary(verbose)
    return problems


def _report(results: list[tuple[str, list[str] | None]]) -> None:
    lines = [f"{label}: {p}" for label, problems in results for p in problems or []]
    checked = sum(1 for _, problems in results if problems is not None)
    assert checked, "no case produced --json output"
    assert not lines, f"{len(lines)} invariant violation(s):\n" + "\n".join(lines)


def test_contract_cases_satisfy_output_invariants(emerge_binary, fixture_env):
    def one(case):
        description, args, _ = case
        return description, _check(emerge_binary, args, case_env(args, fixture_env))

    with ThreadPoolExecutor(WORKERS) as pool:
        _report(list(pool.map(one, CASES)))


@pytest.mark.parametrize(
    "options",
    [["--pretend"], ["--pretend", "--update", "--deep"], ["--pretend", "--emptytree"]],
    ids=["p", "puD", "pe"],
)
def test_fixture_packages_satisfy_output_invariants(options, emerge_binary, fixture_env):
    def one(atom):
        return atom, _check(emerge_binary, [*options, atom], fixture_env)

    with ThreadPoolExecutor(WORKERS) as pool:
        _report(list(pool.map(one, _fixture_atoms())))


def _determinism_args() -> list[tuple[list[str], int | None]]:
    """Each invocation with its expected exit code; `None` (the set
    invocations, which have no CASES row) only requires a normal emerge
    status. Without this, runs that all crash alike would compare equal."""
    return [(args, rc) for _, args, rc in CASES] + [
        (["--pretend", "--update", "--deep", "--newuse", s], None)
        for s in ("@world", "@system", "@selected")
    ]


def _same_and_sane(runs, expected_rc):
    """None if all runs agree and the first has the expected status, else
    a problem string."""
    first = runs[0]
    if expected_rc is None:
        if first.returncode not in (0, 1):
            return f"abnormal exit status {first.returncode}"
    elif first.returncode != expected_rc:
        return f"exit status {first.returncode}, expected {expected_rc}"
    if not all((r.returncode, r.stdout, r.stderr) ==
               (first.returncode, first.stdout, first.stderr) for r in runs[1:]):
        return "differs"
    return None


def test_repeated_runs_are_byte_identical(emerge_binary, fixture_env):
    """§9: each contract case three times; any difference is iteration
    order leaking into output."""

    def one(item):
        args, rc = item
        env = case_env(args, fixture_env)
        runs = [_run(emerge_binary, args, env) for _ in range(3)]
        problem = _same_and_sane(runs, rc)
        return " ".join(args), None if problem is None else [
            "output differs between identical runs" if problem == "differs" else problem]

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, _determinism_args()))
    lines = [label for label, problems in results if problems]
    assert not lines, "non-deterministic output for:\n" + "\n".join(lines)


def test_output_is_identical_under_shuffled_directory_order(emerge_binary, fixture_env):
    """§9's shuffle half (backlog #51): `PORTUALE_SHUFFLE_DIRS` makes every
    production directory read return a seeded, deliberately shuffled order
    (`portage-util`'s `read_dir_entries`). Output must not depend on it."""

    seeds = ("1", "17", "4242")

    def one(item):
        args, rc = item
        runs = [
            _run(emerge_binary, args,
                 {**case_env(args, fixture_env), "PORTUALE_SHUFFLE_DIRS": seed})
            for seed in seeds
        ]
        problem = _same_and_sane(runs, rc)
        return " ".join(args), None if problem is None else [
            "output differs between PORTUALE_SHUFFLE_DIRS seeds " + ", ".join(seeds)
            if problem == "differs" else problem]

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, _determinism_args()))
    lines = [label for label, problems in results if problems]
    assert not lines, "readdir-order-dependent output for:\n" + "\n".join(lines)


def _reversed_repos_conf(tmp_path):
    """A configroot copy of `fixtures/` whose `repos.conf` `[section]`
    blocks are in reverse order (the `[DEFAULT]` header stays first); the
    repos themselves are symlinked, so ROOT can stay the real fixtures."""
    root = tmp_path / "configroot"
    shutil.copytree(FIXTURES_ROOT / "etc", root / "etc", symlinks=True)
    for entry in FIXTURES_ROOT.iterdir():
        if entry.name != "etc":
            (root / entry.name).symlink_to(entry)
    conf = root / "etc" / "portage" / "repos.conf" / "repos.conf"
    sections = re.split(r"(?m)^(?=\[)", conf.read_text())
    header, blocks = sections[0], sections[1:]
    assert len(blocks) > 1, "fixture repos.conf must define several repos"
    conf.write_text(header + "".join(reversed(blocks)))
    return root


def test_repos_conf_section_order_does_not_change_output(emerge_binary, fixture_env, tmp_path):
    """Backlog #51 S1: the repo list is priority-sorted, not file-order
    dependent, so reversing the `[repo]` sections changes nothing."""
    configroot = _reversed_repos_conf(tmp_path)
    env = dict(fixture_env)
    env["PORTAGE_CONFIGROOT"] = str(configroot)
    # The symlinked repos resolve under the scratch configroot, so the
    # compared runs see scratch-pathed updates keys: seed them into the
    # fixtures record (both runs use ROOT=fixtures), or the copied-root
    # run applies the updates to the shared tree and prints the block.
    seed_updates_record(env["ROOT"], configroot_updates_dirs(configroot))

    def one(item):
        args, rc = item
        runs = [_run(emerge_binary, args, case_env(args, fixture_env)),
                _run(emerge_binary, args, case_env(args, env))]
        # Backlog #462: the unmask block names the masking file by absolute
        # configroot path (`# <configroot>/etc/portage/package.mask:`), so
        # the copy's path is normalized before comparing -- section order,
        # not the configroot location, is what this test varies.
        runs[1].stdout = runs[1].stdout.replace(str(configroot), fixture_env["PORTAGE_CONFIGROOT"])
        runs[1].stderr = runs[1].stderr.replace(str(configroot), fixture_env["PORTAGE_CONFIGROOT"])
        problem = _same_and_sane(runs, rc)
        return " ".join(args), None if problem is None else [
            "output differs with repos.conf sections reversed"
            if problem == "differs" else problem]

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, _determinism_args()))
    lines = [label for label, problems in results if problems]
    assert not lines, "repos.conf file-order-dependent output for:\n" + "\n".join(lines)


def test_determinism_helper_rejects_runs_that_agree_but_fail():
    """`_same_and_sane` must not accept identical runs with the wrong exit
    status (the vacuity that hid in the metamorphic tests, backlog #449)."""
    from types import SimpleNamespace

    def run(rc):
        return SimpleNamespace(returncode=rc, stdout="", stderr="")

    assert _same_and_sane([run(101)] * 3, None) == "abnormal exit status 101"
    assert _same_and_sane([run(0)] * 3, 1) == "exit status 0, expected 1"
    assert _same_and_sane([run(0), run(1)], 0) == "differs"
    assert _same_and_sane([run(0)] * 3, 0) is None


# -- the checker itself --------------------------------------------------
# Each synthetic output below carries exactly one past bug class; the
# checker must flag it (a checker that goes blind passes everything).


def _entry(pkg, order, required_by=(), requested=False, outcome="new", slot="0"):
    return {
        "category": "dev-libs", "package": pkg, "merge_order": order,
        "outcome": outcome, "version": "1.0", "slot": slot, "requested": requested,
        "required_by": [{"category": "dev-libs", "package": p} for p in required_by],
        "builds_against_running_root": None,
    }


def _doc(*entries, slot_conflicts=()):
    return {"entries": list(entries), "slot_conflicts": list(slot_conflicts),
            "aborted": None, "_dup_keys": []}


def test_checker_flags_a_wiped_required_by():
    # what-this-proves.md: a destructive required_by_map.remove left later
    # slots with `required_by: []`.
    doc = _doc(_entry("leaf", 0, ()), _entry("root", 1, requested=True))
    problems = inv.check_json(doc)
    assert any("required_by is empty" in p for p in problems)
    assert any("unreachable" in p for p in problems)


def test_checker_flags_an_owner_that_is_neither_entry_nor_installed(tmp_path):
    doc = _doc(_entry("leaf", 0, ("ghost",)), _entry("root", 1, requested=True))
    assert any("neither an entry nor installed" in p
               for p in inv.check_json(doc, root=tmp_path))


def test_checker_flags_a_duplicate_slot_without_a_conflict():
    doc = _doc(_entry("dup", 0, ("root",)), _entry("dup", 1, ("root",)),
               _entry("root", 2, requested=True))
    assert any("appears 2 times" in p for p in inv.check_json(doc))
    conflict = [{"category": "dev-libs", "package": "dup"}]
    assert not inv.check_json(_doc(*_doc(
        _entry("dup", 0, ("root",)), _entry("dup", 1, ("root",)),
        _entry("root", 2, requested=True))["entries"], slot_conflicts=conflict))


def _boot_entry(pkg, order, required_by=()):
    e = _entry(pkg, order, required_by)
    e["bootstrap"] = True
    e["reduced_use"] = ["-useboh"]
    return e


def test_checker_accepts_the_marked_bootstrap_pair():
    # Backlog #753: the boot row plus its definitive rebuild share the
    # slot by construction — the marker distinguishes the rows, so the
    # duplicate-slot check stays quiet (the health checker validates the
    # pair itself).
    doc = _doc(_boot_entry("otherpkg", 0, ("pkgnew",)),
               _entry("pkgnew", 1, ("otherpkg",), requested=True),
               _entry("otherpkg", 2, ("pkgnew",)))
    assert not inv.check_json(doc)


def test_checker_flags_an_orphan_boot_row_and_two_marked_rows():
    # A marked row that is last, or two marked rows for one slot, is not
    # the pair — still a duplicate.
    doc = _doc(_entry("otherpkg", 0, ("pkgnew",), requested=True),
               _boot_entry("otherpkg", 1, ("pkgnew",)))
    assert any("appears 2 times" in p for p in inv.check_json(doc))
    doc = _doc(_boot_entry("otherpkg", 0, ("pkgnew",)),
               _entry("pkgnew", 1, ("otherpkg",), requested=True),
               _boot_entry("otherpkg", 2, ("pkgnew",)))
    assert any("appears 2 times" in p for p in inv.check_json(doc))


def test_checker_flags_a_dependency_merged_after_its_owner():
    doc = _doc(_entry("root", 0, requested=True), _entry("leaf", 1, ("root",)))
    assert any("merges after its owner" in p for p in inv.check_json(doc))


def test_checker_tolerates_a_multi_instance_child_satisfied_earlier():
    # The cp-level required_by can't say which instance owns the edge: the
    # L0 firefox/thunderbird clang/llvm/rust-bin rows are the later
    # instance of a cp whose earlier instance already merged before the
    # owner (backlog #48).
    doc = _doc(
        _entry("multi", 0, ("root",), slot="22"),
        _entry("root", 1, requested=True),
        _entry("multi", 2, ("root",), slot="21"),
    )
    assert not [p for p in inv.check_json(doc) if "merge order" in p]
    # Neither instance before the owner: still flagged.
    late = _doc(_entry("root", 0, requested=True),
                _entry("multi", 2, ("root",), slot="21"),
                _entry("multi", 3, ("root",), slot="22"))
    assert len([p for p in inv.check_json(late) if "merge order" in p]) == 2


def test_checker_tolerates_soft_edges_only():
    # Portage's `ignore_priority` ladder may relax RDEPEND (runtime) and
    # PDEPEND (runtime_post) edges; DEPEND/BDEPEND/IDEPEND never.
    doc = _doc(_entry("root", 0, requested=True), _entry("leaf", 1, ("root",)))
    key = (("dev-libs", "leaf"), ("dev-libs", "root"))
    assert not [p for p in inv.check_json(doc, dep_vars={key: {"RDEPEND"}})
                if "merge order" in p]
    assert not [p for p in inv.check_json(doc, dep_vars={key: {"PDEPEND"}})
                if "merge order" in p]
    assert [p for p in inv.check_json(doc, dep_vars={key: {"BDEPEND"}})
            if "merge order" in p]
    assert [p for p in inv.check_json(doc, dep_vars={key: {"RDEPEND", "BDEPEND"}})
            if "merge order" in p]
    # No metadata: stays strict.
    assert [p for p in inv.check_json(doc, dep_vars={}) if "merge order" in p]


def test_checker_honours_a_vdb_list_snapshot():
    # L0 cannot expose the container's vdb; `parse_vdb_list` is the
    # snapshot the checker takes `installed` from (backlog #48).
    installed = inv.parse_vdb_list("dev-libs/leaf-1.0\ndev-libs/other-2.0-r1\n")
    assert installed == {("dev-libs", "leaf"), ("dev-libs", "other")}
    doc = _doc(_entry("root", 0, requested=True), _entry("leaf", 1, ("root",)))
    assert not [p for p in inv.check_json(doc, installed=installed) if "merge order" in p]


def test_checker_tolerates_a_cycle():
    doc = _doc(_entry("a", 0, ("b",), requested=True), _entry("b", 1, ("a",)))
    assert not [p for p in inv.check_json(doc) if "merge order" in p]


def test_checker_flags_a_repeated_use_flag():
    # The IUSE `x x` double render both implementations shared.
    out = '[ebuild  N     ] dev-libs/foo-1.0::testrepo  USE="x x -y"\n'
    assert inv.check_plain_use(out) == ["dev-libs/foo: USE repeats ['x']"]


def test_checker_flags_wrong_total_counters():
    out = ("[ebuild  N     ] dev-libs/foo-1.0 \n"
           "[ebuild     U  ] dev-libs/bar-2.0 [1.0]\n\n"
           "Total: 2 packages (2 new), Size of downloads: 0 KiB\n")
    problems = inv.check_summary(out)
    assert "Total says 2 new, merge list has 1" in problems
    assert "Total says 0 upgrade, merge list has 1" in problems


def test_checker_flags_a_flush_left_never_reached_tree_row():
    # The first required_by bug surfaced as a flush-left --tree row; the
    # cross-mode check catches the opposite mis-nesting.
    doc = _doc(_entry("leaf", 0, ("other",)), _entry("other", 1, requested=True),
               _entry("root", 2, requested=True))
    tree = ("[ebuild  N     ] dev-libs/root-1.0 \n"
            "[ebuild  N     ]   dev-libs/leaf-1.0 \n"
            "[ebuild  N     ] dev-libs/other-1.0 \n")
    plain = "".join(line.replace("  dev", "dev") + "\n" for line in tree.splitlines())
    problems = inv.check_cross_mode(plain, tree, plain, doc)
    assert any("required_by" in p for p in problems)


def test_checker_flags_a_merge_row_printed_twice_in_tree_mode():
    """#82: a merge node's ancestor occurrence is a `[nomerge]` row, which
    `rows_key` drops, so a *second* `[ebuild]` row for the same package is
    a genuine duplicate -- `--tree` would print the package twice while
    the merge list has it once. The cross-mode check briefly deduped the
    tree rows and could not see this; it compares the list again."""
    doc = _doc(_entry("leaf", 0, ("root",)), _entry("root", 1, requested=True))
    tree = ("[ebuild  N     ] dev-libs/root-1.0 \n"
            "[ebuild  N     ]  dev-libs/leaf-1.0 \n"
            "[ebuild  N     ]  dev-libs/leaf-1.0 \n")
    plain = ("[ebuild  N     ] dev-libs/root-1.0 \n"
             "[ebuild  N     ] dev-libs/leaf-1.0 \n")
    problems = inv.check_cross_mode(plain, tree, plain, doc)
    assert any("--tree merge list != --json entries" in p for p in problems)


def test_checker_parses_binary_build_ids():
    assert inv.split_cpv("dev-libs/foo-1.0-3") == ("dev-libs", "foo", "1.0")
    assert inv.split_cpv("dev-libs/foo-1.0-r3:0::repo") == ("dev-libs", "foo", "1.0-r3")


def test_unparsed_report_names_sites_on_nonzero():
    stderr = ("portuale: unparsed dependency tokens: 2\n"
              "portuale: unparsed dependency sites: graph_lookup=2\n")
    problems = inv.check_unparsed_dep_tokens(stderr)
    assert problems and "graph_lookup=2" in problems[0]


def _with_deps(entry, text):
    return {**entry, "dependencies": {"RDEPEND": text}}


def _holder_doc(child_required_by):
    return _doc(
        _entry("prov", 0, requested=True, outcome="upgrade"),
        _with_deps(_entry("holder", 1, child_required_by, outcome="reinstall"), "dev-libs/prov:="),
        _with_deps(_entry("other", 2, ("prov",), outcome="already_installed"), "dev-libs/prov:="),
        _with_deps(_entry("top", 3, requested=True), ">=dev-libs/holder-1 dev-libs/other"),
    )


_HOLDER_TREE = ("[ebuild     U  ] dev-libs/prov-1.0 \n"
                "[ebuild  N     ] dev-libs/top-1.0 \n"
                "[ebuild   R    ]  dev-libs/holder-1.0 \n")
_HOLDER_PLAIN = "".join(line.replace("]  dev", "] dev") + "\n" for line in _HOLDER_TREE.splitlines())


def test_tree_may_nest_a_co_upgrade_holder_under_a_real_dependent():
    """#732, owner decision 2026-11-12: a holder's `required_by` names the provider that
    moved (#718), `--tree` follows the real edges, so the holder nests under the package
    whose own dependencies name it."""
    doc = _holder_doc(("prov",))
    assert inv.check_cross_mode(_HOLDER_PLAIN, _HOLDER_TREE, _HOLDER_PLAIN, doc) == []


def test_tree_nesting_under_a_parent_that_does_not_name_the_child_is_still_flagged():
    doc = _holder_doc(("prov",))
    doc["entries"][3]["dependencies"] = {"RDEPEND": "dev-libs/other"}
    problems = inv.check_cross_mode(_HOLDER_PLAIN, _HOLDER_TREE, _HOLDER_PLAIN, doc)
    assert any("required_by" in p for p in problems)


def test_tree_nesting_of_a_child_its_owner_names_is_still_flagged():
    """Not a holder: its `required_by` owner depends on it, so `required_by` is the real
    dependent list and a nesting under any other parent is a wrong tree or a wrong list."""
    doc = _holder_doc(("other",))
    doc["entries"][2]["dependencies"] = {"RDEPEND": "dev-libs/holder"}
    problems = inv.check_cross_mode(_HOLDER_PLAIN, _HOLDER_TREE, _HOLDER_PLAIN, doc)
    assert any("required_by" in p for p in problems)
