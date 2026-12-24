"""A rebuild that would break an installed package is skipped, and the installed
package still satisfies the dependency.

`p1176mt` is installed with `USE=nginx` and the configuration no longer enables
the flag. `p1176ngx` (installed, in world) depends on `p1176mt[nginx]`, and
`p1176py` (installed) depends on plain `p1176mt`. Asking for `p1176py` with
`--emptytree` or `-uDN` plans `p1176mt` with `-nginx`; that rebuild is dropped.
The tool instead failed with "there are no ebuilds to satisfy", or, with an
older `p1176mt-0` in the tree, downgraded to it.

The expected rows and the warning come from running Portage 3.0.84 with
`--pretend` on these temporary roots (`PORTAGE_RUNNING_ROOT` set to the root):
exit 0, `[ebuild   R    ] dev-libs/p1176py-1` under `--emptytree` and no row
under `-uDN` (with `[binary ...]` under `--usepkg`), then "WARNING: One or more
updates/rebuilds have been skipped due to a dependency conflict:" naming
`p1176mt-1` against `p1176mt[nginx]` required by the installed `p1176ngx-1`.
The warning's layout differs between the two tools, so only its contents are
checked.

The same holds with `--backtrack=0`, where the rebuild was planned with no
warning, and when `p1176mt` itself is the argument of `-uDN`, which reported a
slot conflict. Portage 3.0.84 skips and warns in all of these.

Temporary roots and a generated repository; only `--pretend` runs are checked.
"""

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _rows
from test_1176_blockers_stop_a_real_run import _binpkgs, _setup

MT = f"{CATEGORY}/p1176mt"
PY = f"{CATEGORY}/p1176py"
SKIPPED = (
    "WARNING: One or more updates/rebuilds have been skipped due to a "
    "dependency conflict:"
)


# The tree's older `p1176mt-0`, by its IUSE: none, one the rebuild would lack
# the flag in, and one that would satisfy `[nginx]`.
@pytest.mark.parametrize("older", [None, "nginx", "+nginx"])
@pytest.mark.parametrize("usepkg", [False, True], ids=["ebuild", "binpkg"])
def test_the_installed_package_is_kept(emerge_binary, tmp_path, older, usepkg):
    ebuilds = [
        ("mt", "1", {"IUSE": "nginx"}),
        ("ngx", "1", {"RDEPEND": "c/p1176mt[nginx]"}),
        ("py", "1", {"RDEPEND": "c/p1176mt"}),
    ]
    if older:
        ebuilds.append(("mt", "0", {"IUSE": older}))
    root, env = _setup(emerge_binary, tmp_path, ebuilds, [])
    env = dict(env, PORTAGE_RUNNING_ROOT=str(root))
    for name, use in (("mt", "nginx"), ("ngx", "nginx"), ("py", "")):
        rc, out = _emerge(
            emerge_binary,
            dict(env, USE=use),
            "--oneshot",
            "--nodeps",
            f"={CATEGORY}/p1176{name}-1",
        )
        assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1176ngx\n")
    flags = []
    if usepkg:
        _binpkgs(emerge_binary, env, MT, PY)
        flags = ["--usepkg"]

    kind = "[binary " if usepkg else "[ebuild "
    update = ["--update", "--deep", "--newuse"]
    for args, atom, merged in (
        (["--emptytree"], PY, [PY]),
        (["--emptytree", "--complete-graph"], PY, [PY]),
        (["--emptytree", "--backtrack=0"], PY, [PY]),
        (update, PY, []),
        ([*update, "--backtrack=0"], PY, []),
        (update, MT, []),
        ([*update, "--backtrack=0"], MT, []),
    ):
        rc, out = _emerge(emerge_binary, env, "--pretend", *args, *flags, atom)
        assert rc == 0, out
        rows = _rows(out)
        assert len(rows) == len(merged), out
        for row, wanted in zip(rows, merged):
            assert row.startswith(kind) and f"{wanted}-1 " in row, out
        assert SKIPPED in out, out
        warning = out.split(SKIPPED)[1]
        assert f"{MT}-1" in warning, out
        # The label is the instance that was planned, as in Portage.
        assert ("(binary)" if usepkg else "(ebuild)") in warning, out
        assert f"{MT}[nginx]" in warning, out
        assert f"{CATEGORY}/p1176ngx-1" in warning, out
        assert f"{MT}-0" not in out, out
