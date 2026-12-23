"""Backlog #1109: the upgrade that triggers slot-operator rebuilds reads `r U`.

`a` and `b` are both built against `lib-1` (`lib:0/1=`); `lib-2` has a new
sub-slot, so upgrading it rebuilds both.

Oracle: Portage 3.0.84 on the same tree and vdb. It marks `lib-2` with `r` for
one argument, for two and for `@world`: each member of
`__auto_slot_operator_replace_installed__` carries the marker.
"""

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario
from test_1110_cross_root_build_and_run_dep import _package
from test_1111_cross_root_state import PREFIX, _install, _lib_ebuild

LIB = f"{CATEGORY}/{PREFIX}lib"


@pytest.mark.parametrize(
    "targets",
    [("a",), ("a", "b"), ("@world",)],
    ids=["one-atom", "two-atoms", "world"],
)
def test_the_replaced_provider_is_marked(emerge_binary, tmp_path, targets):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for version in ("1", "2"):
        _lib_ebuild(repo, version, f"0/{version}")
    built = f"{LIB}:="
    for name in ("a", "b"):
        _package(repo, PREFIX + name, {"RDEPEND": built, "DEPEND": built})
    write_repo_categories(repo)
    _install(root, "lib", "1", {}, "0/1")
    bound = f"{LIB}:0/1="
    for name in ("a", "b"):
        _install(root, name, "1", {"RDEPEND": bound, "DEPEND": bound})
    (root / "var/lib/portage/world").write_text(
        "".join(f"{CATEGORY}/{PREFIX}{name}\n" for name in ("a", "b"))
    )
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    atoms = [
        t if t.startswith("@") else f"{CATEGORY}/{PREFIX}{t}" for t in targets
    ]

    rc, out = _emerge(emerge_binary, env, "-p", "-uD", *atoms)

    assert rc == 0, out
    rows = sorted(
        (line[len("[ebuild"):line.index("]")].split(), line.split("] ")[1].split()[0])
        for line in out.splitlines()
        if line.startswith("[ebuild")
    )
    assert rows == sorted(
        [
            (["r", "U"], f"{LIB}-2"),
            (["rR"], f"{CATEGORY}/{PREFIX}a-1"),
            (["rR"], f"{CATEGORY}/{PREFIX}b-1"),
        ]
    ), out
