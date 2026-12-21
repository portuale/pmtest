"""Black-box contract suite for the atom-matching portuale (see
LLM/agent-context.md and crates/portage-dep/src/lib.rs). Drives the
Python harness (a thin wrapper around Portage's `portage.dep.Atom` /
`match_from_list`) and the Rust harness identically via subprocess, and
asserts their outputs are byte-for-byte the same. Neither harness's
internals are imported directly.
"""

import subprocess
from pathlib import Path

import pytest

PARSE_VALID_ATOMS = [
    "dev-libs/foo",
    "sys-apps/portage",
    "=dev-libs/foo-1.2.3",
    "=dev-libs/foo-1.2.3-r1",
    ">=dev-libs/foo-1.2.3-r1",
    ">dev-libs/foo-1.0",
    "<=dev-libs/foo-2.0",
    "<dev-libs/foo-2.0",
    "~dev-libs/foo-1.2.3",
    "!dev-libs/foo",
    "!!dev-libs/foo",
    "!>=dev-libs/foo-1.0",
    "dev-libs/foo:2",
    "dev-libs/foo:2/2.1",
    ">=dev-libs/foo-1.0:0",
    "dev-libs/foo-bar",  # package name itself containing a hyphen
    "dev-libs/foo-bar:1.0-2",  # hyphenated package name plus a dotted slot
    "=dev-libs/foo-1.0b",  # letter suffix
    "=dev-libs/foo-1.0_pre2",  # underscore suffix
    "=dev-libs/foo-1.0_alpha3-r4",
    "!=dev-libs/foo-1.0_p1-r0",  # explicit -r0 (tree-wide differential, §3)
    "dev-libs/foo:=",  # slot operator, no explicit slot: any slot acceptable
    "dev-libs/foo:*",  # same, "*" form
    "dev-libs/foo:0=",  # slot operator with an explicit slot ("slot=" form)
    "dev-libs/foo:0/1=",  # slot operator with an explicit slot AND sub-slot
    ">=dev-libs/foo-1.0:0=",  # slot operator combined with a version operator
    "dev-libs/foo[bar]",  # USE dep, "must be enabled" form
    "dev-libs/foo[-bar]",  # "must be disabled" form
    "dev-libs/foo[bar?]",  # "enabled if enabled on the owner" form
    "dev-libs/foo[!bar?]",  # "disabled if disabled on the owner" form
    "dev-libs/foo[bar=]",  # "same as the owner" form
    "dev-libs/foo[!bar=]",  # "opposite of the owner" form
    "dev-libs/foo[bar(+)]",  # 4-style default: assume enabled if not in IUSE
    "dev-libs/foo[bar(-)]",  # 4-style default: assume disabled if not in IUSE
    "dev-libs/foo[bar(+)=]",  # default combined with an operator form
    "dev-libs/foo[bar,-baz,qux?]",  # multiple comma-separated requirements
    "dev-libs/foo[bar(+),bar(+)]",  # same flag repeated with a CONSISTENT default: fine
    "dev-libs/foo:0[bar]",  # USE dep combined with a plain slot
    "dev-libs/foo:0=[bar]",  # USE dep combined with a slot operator
    ">=dev-libs/foo-1.0[bar]",  # USE dep combined with a version operator
    "=dev-libs/foo-1.2.3*",  # "=*" glob version operator (PMS 8.3.1)
    "=dev-libs/foo-1.2.3-r1*",  # glob combined with an explicit revision
    "=dev-libs/foo-1*",  # single version component before the glob
    "dev-libs/foo::gentoo",  # "::reponame" repo constraint (PMS 3.1.5)
    "=dev-libs/foo-1.2.3:0::gentoo",  # combined with a version operator and slot
    "dev-libs/foo::gentoo[bar]",  # combined with a USE dep
    "dev-libs/foo:0=::gentoo",  # combined with a slot operator
]

# Not valid at all, or valid PMS atoms that use a feature outside the v1
# grammar portuale ports (see portage-dep/src/lib.rs's module doc
# comment).
PARSE_INVALID_ATOMS = [
    "not-an-atom",
    "dev-libs/",
    "/foo",
    "dev-libs/foo-1.2.3",  # bare version with no operator: not a valid atom
    "dev-libs/foo::",  # empty repo name after "::": invalid
    "dev-libs/foo::-gentoo",  # PMS 3.1.5: repo name must not begin with "-"
    ">=dev-libs/foo-1.2.3*",  # PMS 8.3.1: "*" is illegal with any operator
    "<dev-libs/foo-1.2.3*",   # other than "=" -- not silently truncated
    "~dev-libs/foo-1.2.3*",   # or accepted under the wrong operator
    "*/foo-1",  # extended/wildcard syntax: out of v1 scope
    "dev-libs/foo-1.0@2",  # build id: out of v1 scope
    "dev-libs/foo-bar-2",  # bare atom whose package name would end in
    "dev-libs/foo-2",  # something version-like: ambiguous under PMS, rejected
    "dev-libs/foo:",  # bare trailing ":" with nothing after it: invalid
    "dev-libs/foo:0*",  # explicit slot combined with "*": invalid ("*" means
                         # "any slot", contradictory with a specific one)
    "dev-libs/foo[]",  # empty USE-dep brackets: invalid
    "dev-libs/foo[-bar=]",  # "-" prefix combined with "=" suffix: not a real
    "dev-libs/foo[-bar?]",  # operator, even though the per-token regex alone
                             # would syntactically match it
    "dev-libs/foo[bar(+),bar(-)]",  # same flag, conflicting 4-style defaults
    "dev-libs/foo[bar(+),-bar]",  # same flag, default vs. no-default conflict
    "dev-libs/foo[bar][baz]",  # two bracket groups: only one is ever allowed
    "dev-libs/foo[ bar]",  # whitespace inside the brackets: invalid
]


def _run(cmd: list[str], *args: str) -> str:
    result = subprocess.run(
        [*cmd, *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


# S2 parse modes: flag argv shared by both harnesses (the atom is always the
# last arg). Portage is the oracle for every expected value; the S2 battery
# TSV below carries the message-level pins, these rows carry parity.
PARSE_MODES: list[list[str]] = [
    [],
    ["--eapi", "5"],
    ["--eapi", "7"],
    ["--eapi", "8"],
    ["--eapi", "9"],
    ["--eapi", "10"],
    ["--eapi", "8", "--allow-build-id", "1"],
    ["--allow-repo", "0", "--allow-build-id", "0"],
    ["--allow-wildcard", "--allow-repo", "1"],
]


@pytest.mark.parametrize("mode", PARSE_MODES)
@pytest.mark.parametrize("atom", PARSE_VALID_ATOMS + PARSE_INVALID_ATOMS)
def test_parse_modes_match_between_implementations(
    atom, mode, atom_harness_python, atom_harness_rust
):
    """PARSE_MODES x the existing atom lists: byte parity only (validity
    differs per mode -- e.g. `dev-libs/foo::gentoo` is INVALID with
    `--eapi 8` -- so only equality is asserted)."""
    python_result = _run(atom_harness_python, "parse", *mode, atom)
    rust_result = _run([str(atom_harness_rust)], "parse", *mode, atom)
    assert rust_result == python_result


# The S2 oracle battery: the 86 probe strings of
# LLM/evidence/2026-10-11-341-oracle/probe_atoms.py (the tail three are the
# #510 atoms, added by backlog #528), re-probed live into
# crates/portage-dep/src/testdata/atoms-3.0.84.tsv by
# LLM/tools/atom_oracle_table.py. The 6 rows tagged S3OK need the wildcard
# branch (S3, now implemented); other S3* verdicts stay skipped. Match
# parity for build-id atoms is intentionally out of scope (S2 review C-1;
# pinned by the Rust unit test `eq_build_id_atom_matches_no_plain_candidate`),
# so this is parse-only.
_TSV_MODES = {
    "None": [],
    "e5": ["--eapi", "5"],
    "e7": ["--eapi", "7"],
    "e8": ["--eapi", "8"],
    "e9": ["--eapi", "9"],
    "eX": ["--eapi", "10"],
    "e8+bid": ["--eapi", "8", "--allow-build-id", "1"],
    "None-repo": ["--allow-repo", "0", "--allow-build-id", "0"],
    "wild": ["--allow-wildcard", "--allow-repo", "1"],
}


def _battery_rows():
    tsv = (
        Path(__file__).resolve().parents[2]
        / "portuale"
        / "crates"
        / "portage-dep"
        / "src"
        / "testdata"
        / "atoms-3.0.84.tsv"
    )
    rows = []
    for line in tsv.read_text().splitlines()[1:]:
        if not line:
            continue
        atom, mode, verdict, _detail = line.split("\t")
        if verdict.startswith("S3") and verdict != "S3OK":
            continue
        rows.append((atom, mode))
    return rows


@pytest.mark.parametrize("atom,mode", _battery_rows())
def test_oracle_battery_matches_between_implementations(
    atom, mode, atom_harness_python, atom_harness_rust
):
    flags = _TSV_MODES[mode]
    python_result = _run(atom_harness_python, "parse", *flags, atom)
    rust_result = _run([str(atom_harness_rust)], "parse", *flags, atom)
    assert rust_result == python_result


@pytest.mark.parametrize("atom", PARSE_VALID_ATOMS)
def test_parse_valid_atom_matches_between_implementations(
    atom, atom_harness_python, atom_harness_rust
):
    python_result = _run(atom_harness_python, "parse", atom)
    rust_result = _run([str(atom_harness_rust)], "parse", atom)
    assert rust_result == python_result
    assert python_result != "INVALID"


@pytest.mark.parametrize("atom", PARSE_INVALID_ATOMS)
def test_parse_invalid_atom_matches_between_implementations(
    atom, atom_harness_python, atom_harness_rust
):
    python_result = _run(atom_harness_python, "parse", atom)
    rust_result = _run([str(atom_harness_rust)], "parse", atom)
    assert python_result == "INVALID"
    assert rust_result == python_result


CANDIDATES = [
    "dev-libs/foo-1.0",
    "dev-libs/foo-1.2.3",
    "dev-libs/foo-1.2.3-r1",
    "dev-libs/foo-1.2.3-r1:2/2.1",
    "dev-libs/foo-2.0:3",
    "dev-libs/foo-2.0:3/1.0",
    "dev-libs/foo-0.9:2",
    "dev-libs/bar-1.0",
    "dev-libs/foobar-1.0",  # same prefix, different package: must not match
]

MATCH_CASES = [
    # (atom, candidates)
    ("dev-libs/foo", CANDIDATES),
    ("=dev-libs/foo-1.2.3", CANDIDATES),
    ("=dev-libs/foo-1.2.3-r1", CANDIDATES),
    ("=dev-libs/foo-1.2.3-r0", CANDIDATES),  # r0 must equal the un-revisioned "1.2.3"
    ("~dev-libs/foo-1.2.3", CANDIDATES),
    (">=dev-libs/foo-1.2.3", CANDIDATES),
    (">dev-libs/foo-1.2.3", CANDIDATES),
    ("<=dev-libs/foo-1.2.3", CANDIDATES),
    ("<dev-libs/foo-1.2.3", CANDIDATES),
    ("dev-libs/foo:2", CANDIDATES),
    ("dev-libs/foo:2/2.1", CANDIDATES),
    ("dev-libs/foo:3/1.0", CANDIDATES),
    ("dev-libs/foo:9", CANDIDATES),  # slot nothing matches
    ("!dev-libs/foo", CANDIDATES),  # blocker: matches same as non-blocker
    (">=dev-libs/nonexistent-1.0", CANDIDATES),  # no matches at all
    # a candidate with no slot info must still pass a slotted atom, per the
    # Portage `match_from_list`'s "unknown slot isn't filtered" behavior.
    ("dev-libs/foo:2", ["dev-libs/foo-1.0", "dev-libs/foo-1.0:2"]),
    # slot operators, no explicit slot: match every candidate regardless
    # of its own slot -- matches_slot's early "atom.slot is None" return,
    # same path a plain unslotted atom already takes.
    ("dev-libs/foo:=", CANDIDATES),
    ("dev-libs/foo:*", CANDIDATES),
    # slot operator WITH an explicit slot ("slot=" form): filters by that
    # slot exactly like a plain ":slot" atom would -- the operator itself
    # adds no additional matching constraint.
    ("dev-libs/foo:2=", CANDIDATES),
    ("dev-libs/foo:3=", CANDIDATES),
    ("dev-libs/foo:9=", CANDIDATES),  # explicit slot nothing matches
    # USE deps: parsed but never enforced by matching (see portage-dep's
    # module doc comment) -- verified this isn't an invented divergence:
    # Portage `match_from_list`, given these same plain-string candidates
    # (no .use/.iuse attributes), skips its own USE-dep filtering
    # entirely too, so "[bar]" and "[-bar]" must match the identical set.
    ("dev-libs/foo[bar]", CANDIDATES),
    ("dev-libs/foo[-bar]", CANDIDATES),
    ("dev-libs/foo:2[bar?]", CANDIDATES),  # combined with a slot restriction
]

# "=*" glob version operator (PMS 8.3.1): dedicated candidates exercising
# the component-boundary rule (bug 560466: "1*" must not match "10", even
# though "10" literally starts with "1") and the "leading zeros" special
# case Portage `match_from_list`'s own "=*" branch applies before comparing
# (see portage-dep's normalize_leading_zeros doc comment) -- neither is
# covered by the plain CANDIDATES list above.
GLOB_CANDIDATES = [
    "dev-libs/foo-1.2",
    "dev-libs/foo-1.20",  # digit immediately after the "1.2" prefix: NOT a
                           # real boundary, must not match "=...-1.2*"
    "dev-libs/foo-1.2.3",  # "." after the prefix: a real boundary
    "dev-libs/foo-1.2-r1",  # "-" after the prefix: a real boundary too
    "dev-libs/foo-1.3",  # doesn't share the "1.2" prefix at all
    "dev-libs/foo-1",
    "dev-libs/foo-10",  # bug 560466's own example: "1*" must not match this
    "dev-libs/foo-1b",  # letter suffix right after "1": digit/non-digit
                         # adjacency, a real boundary
]

MATCH_CASES += [
    ("=dev-libs/foo-1.2*", GLOB_CANDIDATES),
    ("=dev-libs/foo-1*", GLOB_CANDIDATES),
    # leading zeros in the atom's own version are normalized before the
    # prefix comparison, so "01*" behaves identically to "1*" above.
    ("=dev-libs/foo-01*", GLOB_CANDIDATES),
    # a glob combined with an explicit revision: the boundary rule applies
    # to the revision digits too, not just the plain version.
    ("=dev-libs/foo-1.2-r1*", ["dev-libs/foo-1.2-r1", "dev-libs/foo-1.2-r10"]),
    # redundant leading zeros in a CANDIDATE's own version are normalized
    # too, not just the atom's -- "00.5" is numerically identical to "0.5".
    ("=dev-libs/foo-0.5*", ["dev-libs/foo-0.5", "dev-libs/foo-0.50", "dev-libs/foo-00.5"]),
]

# "::reponame" repo constraint (PMS 3.1.5): Portage `match_from_list`'s own
# final post-pass filter -- only ever rejects a candidate that carries a
# KNOWN, different repo; a repo-less candidate string always passes
# regardless of what the atom asks for (Portage `dep_getrepo`'s own
# "unknown, not absent" semantics for a plain string).
REPO_CANDIDATES = [
    "dev-libs/foo-1.0",  # no "::repo" at all: must pass every repo-constrained
                          # atom, not just a matching one
    "dev-libs/foo-1.0::gentoo",
    "dev-libs/foo-1.0::other-repo",
    "dev-libs/foo-2.0:0::gentoo",  # combined with an explicit slot
]

MATCH_CASES += [
    ("dev-libs/foo::gentoo", REPO_CANDIDATES),
    ("dev-libs/foo::other-repo", REPO_CANDIDATES),
    ("dev-libs/foo::nonexistent-repo", REPO_CANDIDATES),  # no repo-tagged
                                                            # candidate matches;
                                                            # the repo-less one still does
    ("dev-libs/foo", REPO_CANDIDATES),  # no repo constraint at all: matches
                                         # every candidate regardless of its own repo
    ("dev-libs/foo:0::gentoo", REPO_CANDIDATES),  # repo constraint combined
                                                    # with an explicit slot
]

# Extended (wildcard) atoms (#341 S3): Portage `match_from_list` re-parses
# with `allow_wildcard=True, allow_repo=True`, so these match here while the
# default `parse` mode still reports them INVALID. Expected sets are Portage's
# own (`probe_match.py` shape, re-run live 2026-10-12 with these strings):
# `*/foo*`, `dev-libs/fo*` and `*/*:0` match all four; `=*/foo-*1*` and
# `*-libs/f*o` match the three `foo` ones; `=dev-libs/foo*-*12*` and
# `*/*::x` match only the `foobar` one (the `foo` candidates carry
# `::gentoo`, as in the oracle -- a repo-less candidate would pass any
# `::repo` filter, review C-2).
EXTENDED_MATCH_CANDIDATES = [
    "dev-libs/foo-1.0::gentoo",
    "dev-libs/foo-1.0-r1::gentoo",
    "dev-libs/foo-10::gentoo",
    "dev-libs/foobar-1.12::x",
]

MATCH_CASES += [
    ("*/foo*", EXTENDED_MATCH_CANDIDATES),
    ("dev-libs/fo*", EXTENDED_MATCH_CANDIDATES),
    ("*/*:0", EXTENDED_MATCH_CANDIDATES),
    ("=*/foo-*1*", EXTENDED_MATCH_CANDIDATES),
    ("*-libs/f*o", EXTENDED_MATCH_CANDIDATES),
    ("=dev-libs/foo*-*12*", EXTENDED_MATCH_CANDIDATES),
    ("*/*::x", EXTENDED_MATCH_CANDIDATES),
]


@pytest.mark.parametrize("atom,candidates", MATCH_CASES)
def test_match_matches_between_implementations(
    atom, candidates, atom_harness_python, atom_harness_rust
):
    python_result = _run(atom_harness_python, "match", atom, *candidates)
    rust_result = _run([str(atom_harness_rust)], "match", atom, *candidates)
    assert rust_result == python_result


# extract_affecting_use: Portage's own test corpus
# (lib/portage/tests/dep/test_extract_affecting_use.py) -- 23 well-formed
# + 15 malformed, plus the docstring example -- run through both harnesses
# (Python = Portage's function; Rust = portage_dep's port).
AFFECTING_CASES = [
    ("A", "a? ( A ) !b? ( B ) !c? ( C ) d? ( D )"),
    ("B", "a? ( A ) !b? ( B ) !c? ( C ) d? ( D )"),
    ("C", "a? ( A ) !b? ( B ) !c? ( C ) d? ( D )"),
    ("D", "a? ( A ) !b? ( B ) !c? ( C ) d? ( D )"),
    ("AB", "a? ( b? ( AB ) )"),
    ("ABC", "a? ( b? ( c? ( ABC ) ) )"),
    ("A", "a? ( A b? ( c? ( ABC ) AB ) )"),
    ("AB", "a? ( A b? ( c? ( ABC ) AB ) )"),
    ("ABC", "a? ( A b? ( c? ( ABC ) AB ) )"),
    ("X", "a? ( A b? ( c? ( ABC ) AB ) ) X"),
    ("X", "X a? ( A b? ( c? ( ABC ) AB ) )"),
    ("A", "ab? ( || ( A B ) )"),
    ("B", "!ab? ( || ( A B ) )"),
    ("A", "ab? ( || ( A || ( b? ( || ( B C ) ) ) ) )"),
    ("B", "ab? ( || ( A || ( b? ( || ( B C ) ) ) ) )"),
    ("C", "ab? ( || ( A || ( b? ( || ( B C ) ) ) ) )"),
    ("A", "( ab? ( || ( ( A ) || ( b? ( ( ( || ( B ( C ) ) ) ) ) ) ) ) )"),
    ("B", "( ab? ( || ( ( A ) || ( b? ( ( ( || ( B ( C ) ) ) ) ) ) ) ) )"),
    ("C", "( ab? ( || ( ( A ) || ( b? ( ( ( || ( B ( C ) ) ) ) ) ) ) ) )"),
    ("B", "a? ( A )"),
    ("B", "a? ( || ( A B ) )"),
    (">=dev-lang/php-5.2[pcre(+)]", "a? ( >=dev-lang/php-5.2[pcre(+)] )"),
    (
        "dev-libs/cyrus-sasl",
        "sasl? ( dev-libs/cyrus-sasl ) !minimal? ( cxx? ( dev-libs/cyrus-sasl ) )",
    ),
    # malformed -> "INVALID" on both
    ("A", "? ( A )"),
    ("A", "!? ( A )"),
    ("A", "( A"),
    ("A", "A )"),
    ("A", "||( A B )"),
    ("A", "|| (A B )"),
    ("A", "|| ( A B)"),
    ("A", "|| ( A B"),
    ("A", "|| A B )"),
    ("A", "|| A B"),
    ("A", "|| ( A B ) )"),
    ("A", "|| || B C"),
    ("A", "|| ( A B || )"),
    ("A", "a? A"),
    ("A", "( || ( || || ( A ) foo? ( B ) ) )"),
]


@pytest.mark.parametrize("atom,dep", AFFECTING_CASES)
def test_affecting_matches_between_implementations(
    atom, dep, atom_harness_python, atom_harness_rust
):
    python_result = _run(atom_harness_python, "affecting", atom, *dep.split())
    rust_result = _run([str(atom_harness_rust)], "affecting", atom, *dep.split())
    assert rust_result == python_result


def test_match_of_invalid_atom_is_invalid_in_both(
    atom_harness_python, atom_harness_rust
):
    python_result = _run(
        atom_harness_python, "match", "dev-libs/foo::-gentoo", *CANDIDATES
    )
    rust_result = _run(
        [str(atom_harness_rust)], "match", "dev-libs/foo::-gentoo", *CANDIDATES
    )
    assert python_result == "INVALID"
    assert rust_result == python_result


def test_batch_mode_output_matches(atom_harness_python, atom_harness_rust):
    """Exercises benchmark-shaped batch mode: many operations fed to a
    single process invocation via stdin."""
    # The batch protocol is a single whitespace-delimited line per
    # operation ("parse <atom>"), so an atom containing a literal space
    # (e.g. the "[ bar]" invalid-USE-dep case) can't be represented in it
    # at all -- unrelated to what this test is actually exercising (many
    # operations in one process), so it's excluded here; it's still
    # covered by the single-shot parity test above.
    all_atoms = [a for a in PARSE_VALID_ATOMS + PARSE_INVALID_ATOMS if " " not in a]
    lines = [f"parse {a}" for a in all_atoms]
    lines += [f"match {atom} {' '.join(candidates)}" for atom, candidates in MATCH_CASES]
    lines += [f"affecting {atom} {dep}" for atom, dep in AFFECTING_CASES]
    stdin_data = "\n".join(lines) + "\n"

    python_out = subprocess.run(
        [*atom_harness_python, "batch"],
        input=stdin_data,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    rust_out = subprocess.run(
        [str(atom_harness_rust), "batch"],
        input=stdin_data,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert rust_out == python_out
    assert len(rust_out.splitlines()) == len(lines)
