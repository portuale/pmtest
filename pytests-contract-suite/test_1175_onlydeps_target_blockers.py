"""Backlog #1175: a requested package that `--onlydeps` leaves out is never
merged, so its blockers remove nothing and abort nothing, and a blocker on the
version that is not merged does not count. The installed instance of that
package stays, and so do its blockers. A requested package that another package
in the plan depends on is merged, and its blockers count.

Portage 3.0.84 does the same: `_emerge/depgraph.py`, `_add_dep`, "safe to
ignore blockers if the parent is an --onlydeps node".

Temporary roots and a generated repository. The oracle is the installed
database and the printed rows.
"""

import hashlib
import re

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)
from test_1167_remote_unmerge import _mrg

APP = f"{CATEGORY}/p1175app"
LIB = f"{CATEGORY}/p1175lib"
OLD = f"{CATEGORY}/p1175old"


def _ebuild(repo, name, version="1", **keys):
    """One tree ebuild with its md5-cache entry. `c/` names the category."""
    pf = f"{name}-{version}"
    keys = {k: v.replace("c/", f"{CATEGORY}/") for k, v in keys.items()}
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        + "".join(f'{k}="{v}"\n' for k, v in keys.items())
        + "S=${WORKDIR}\nsrc_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v-${PV} || die\n}\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        "SLOT=0\n"
        + "".join(f"{k}={v}\n" for k, v in keys.items())
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(emerge_binary, tmp_path, ebuilds, installed):
    """`ebuilds` is `(name, version, keys)`; `installed` is a list of `pf`."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name, version, keys in ebuilds:
        _ebuild(repo, f"p1175{name}", version, **keys)
    write_repo_categories(repo)
    for pf in installed:
        rc, out = _emerge(
            emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1175{pf}"
        )
        assert rc == 0, out
    return root, env


def _rows(out, kind="ebuild|binary|uninstall"):
    return [
        m.group(1).removeprefix(f"{CATEGORY}/p1175")
        for m in re.finditer(rf"^\[(?:{kind})[^\]]*\] +([^\s:]+)", out, re.M)
    ]


def _app(**keys):
    keys.setdefault("RDEPEND", "c/p1175lib")
    return ("app", "1", keys)


LIB_1 = ("lib", "1", {})
OLD_1 = ("old", "1", {})

# name: (ebuilds, installed)
IGNORED = {
    "weak": ([_app(RDEPEND="c/p1175lib !c/p1175old"), LIB_1, OLD_1], ["old-1"]),
    "strong": ([_app(RDEPEND="c/p1175lib !!c/p1175old"), LIB_1, OLD_1], ["old-1"]),
    "build": ([_app(DEPEND="!!c/p1175old"), LIB_1, OLD_1], ["old-1"]),
    "on_own_dependency": ([_app(RDEPEND="c/p1175lib !!c/p1175lib"), LIB_1], []),
    "on_what_a_dependency_needs": (
        [
            _app(RDEPEND="c/p1175lib !c/p1175old"),
            ("lib", "1", {"RDEPEND": "c/p1175old"}),
            OLD_1,
        ],
        ["old-1"],
    ),
    "dependency_blocks_the_target": (
        [_app(), ("lib", "1", {"RDEPEND": "!!c/p1175app"})],
        [],
    ),
    "dependency_blocks_the_new_version": (
        [
            ("app", "1", {}),
            ("app", "2", {"RDEPEND": "c/p1175lib"}),
            ("lib", "1", {"RDEPEND": "!>=c/p1175app-2"}),
        ],
        ["app-1"],
    ),
    "installed_blocks_the_target": (
        [_app(), LIB_1, ("old", "1", {"RDEPEND": "!c/p1175app"})],
        ["old-1"],
    ),
}


@pytest.mark.parametrize("case", IGNORED)
@pytest.mark.parametrize("tree", [[], ["--tree"]], ids=["flat", "tree"])
def test_a_blocker_with_no_merge_does_nothing(emerge_binary, tmp_path, case, tree):
    root, env = _setup(emerge_binary, tmp_path, *IGNORED[case])
    had_old = _installed(root, "p1175old-1")
    rc, shown = _emerge(
        emerge_binary, env, "--pretend", "--verbose", "--onlydeps", *tree, APP
    )
    assert rc == 0, shown
    assert _rows(shown) == ["lib-1"], shown
    assert "[blocks" not in shown, shown
    assert re.search(r"Total: 1 package \(1 new\)", shown), shown
    assert "Conflict:" not in shown, shown

    rc, out = _emerge(emerge_binary, env, "--onlydeps", *tree, APP)
    assert rc == 0, out
    assert _installed(root, "p1175lib-1"), out
    assert _installed(root, "p1175old-1") == had_old, out


APPLIES = {
    # A blocker of a dependency, on a package nothing keeps.
    "from_a_dependency": (
        [_app(), ("lib", "1", {"RDEPEND": "!c/p1175old"}), OLD_1],
        ["old-1"],
        [APP],
    ),
    # The requested package is also a dependency, so it is merged.
    "requested_and_depended_on": (
        [
            _app(RDEPEND="c/p1175lib"),
            ("lib", "1", {"RDEPEND": "!c/p1175old"}),
            OLD_1,
        ],
        ["old-1"],
        [APP, LIB],
    ),
}


@pytest.mark.parametrize("case", APPLIES)
def test_a_merged_package_keeps_its_blockers(emerge_binary, tmp_path, case):
    ebuilds, installed, atoms = APPLIES[case]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed)
    rc, shown = _emerge(emerge_binary, env, "--pretend", "--onlydeps", *atoms)
    assert rc == 0, shown
    assert _rows(shown) == ["lib-1", "old-1"], shown
    assert "[blocks b" in shown, shown
    rc, out = _emerge(emerge_binary, env, "--onlydeps", *atoms)
    assert rc == 0, out
    assert _installed(root, "p1175lib-1"), out
    assert not _installed(root, "p1175old-1"), out


def test_an_installed_target_still_blocks(emerge_binary, tmp_path):
    """The installed target stays, so what it blocks cannot be merged beside
    it. `--verbose`: the run fails on a blocker only when it prints its list."""
    ebuilds = [
        ("app", "1", {"RDEPEND": "!c/p1175lib"}),
        ("app", "2", {"RDEPEND": "c/p1175lib"}),
        LIB_1,
    ]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["app-1"])
    for extra in (["--pretend"], ["--verbose"]):
        rc, out = _emerge(emerge_binary, env, *extra, "--onlydeps", APP)
        assert rc == 1, out
        assert out.count("[blocks B") == 1, out
    assert _installed(root, "p1175app-1"), out
    assert not _installed(root, "p1175lib-1"), out


BLOCKS_TARGET = [
    ("app", "1", {}),
    ("app", "2", {"RDEPEND": "c/p1175lib"}),
    ("lib", "1", {"RDEPEND": "!c/p1175app"}),
]


def test_an_installed_target_the_atom_names_is_kept(emerge_binary, tmp_path):
    """The dependency blocks the installed target, which the run does not
    replace and the argument still names."""
    root, env = _setup(emerge_binary, tmp_path, BLOCKS_TARGET, ["app-1"])
    rc, out = _emerge(emerge_binary, env, "--onlydeps", APP)
    assert _installed(root, "p1175app-1"), out
    assert not _installed(root, "p1175lib-1"), out


def test_an_installed_target_the_atom_does_not_name_is_removed(
    emerge_binary, tmp_path
):
    root, env = _setup(emerge_binary, tmp_path, BLOCKS_TARGET, ["app-1"])
    rc, out = _emerge(emerge_binary, env, "--onlydeps", f"={APP}-2")
    assert rc == 0, out
    assert _installed(root, "p1175lib-1"), out
    assert not _installed(root, "p1175app-1"), out
    assert not _installed(root, "p1175app-2"), out


@pytest.mark.parametrize("solver", ["pubgrub"])
def test_the_other_solver_ignores_them_too(emerge_binary, tmp_path, solver):
    root, env = _setup(emerge_binary, tmp_path, *IGNORED["strong"])
    rc, out = _emerge(
        emerge_binary, env, f"--solver={solver}", "--onlydeps", APP
    )
    assert rc == 0, out
    assert _installed(root, "p1175old-1"), out
    assert not _installed(root, "p1175app-1"), out


def test_buildpkgonly_removes_nothing(emerge_binary, tmp_path):
    ebuilds, installed = IGNORED["build"]
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed + ["lib-1"])
    rc, shown = _emerge(
        emerge_binary, env, "--pretend", "--onlydeps", "--buildpkgonly", APP
    )
    assert rc == 0, shown
    assert _rows(shown) == [], shown
    assert "[blocks" not in shown, shown
    rc, out = _emerge(emerge_binary, env, "--onlydeps", "--buildpkgonly", APP)
    assert rc == 0, out
    assert _installed(root, "p1175old-1"), out


@pytest.mark.parametrize("case", ["strong", "installed_blocks_the_target"])
def test_a_remote_install_removes_nothing(emerge_binary, mrg_binary, tmp_path, case):
    client, env = _setup(emerge_binary, tmp_path, *IGNORED[case])
    for name in (APP, LIB):
        rc, out = _emerge(
            emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps", name
        )
        assert rc == 0, out
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client, "--getbinpkgonly", "--onlydeps", APP
    )
    assert rc == 0, out
    assert _installed(client, "p1175lib-1"), out
    assert _installed(client, "p1175old-1"), out
    assert not _installed(client, "p1175app-1"), out
