"""Backlog #1246: `--buildpkgonly` accepts a dependency the installed version satisfies.

Portage 3.0.84 checks the build-only graph with
`DepPrioritySatisfiedRange.ignore_medium`: an edge to a package that is also
built this run is ignored when an installed package already satisfies the atom
(`_emerge/depgraph.py`, `_resolve`: `graph_copy.hasallzeros(...)`; fixture
`g8_bpo`). An upgrade of both packages is therefore accepted, while a
directory that is not installed at all still refuses.
"""

import hashlib

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

A = f"{CATEGORY}/a"
B = f"{CATEGORY}/b"


def _pkg(repo, name, version="1", **keys):
    pf = f"{name}-{version}"
    keys = {k: v.replace("c/", f"{CATEGORY}/") for k, v in keys.items()}
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        + "".join(f'{k}="{v}"\n' for k, v in keys.items())
        + "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        "SLOT=0\n"
        + "".join(f"{k}={v}\n" for k, v in keys.items() if k != "KEYWORDS")
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _vdb(root, name, version="1", rdepend=""):
    vdb = root / "var/db/pkg" / CATEGORY / f"{name}-{version}"
    vdb.mkdir(parents=True, exist_ok=True)
    for key, value in (
        ("CATEGORY", CATEGORY),
        ("PF", f"{name}-{version}"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("RDEPEND", rdepend),
        ("repository", "t1073"),
    ):
        (vdb / key).write_text(value + "\n")


def _scene(emerge_binary, tmp_path, installed_b):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    deps = {"DEPEND": f"{CATEGORY}/b", "RDEPEND": f"{CATEGORY}/b"}
    _pkg(repo, "a", "2", **deps)
    _pkg(repo, "b", "2")
    write_repo_categories(repo)
    _vdb(root, "a", "1")
    if installed_b:
        _vdb(root, "b", "1")
    return root, env


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "args",
    [
        ["--buildpkgonly", f"{CATEGORY}/a", f"{CATEGORY}/b"],
        ["--buildpkgonly", "--update", "--deep", f"{CATEGORY}/a"],
    ],
    ids=["both-args", "update-deep"],
)
def test_buildpkgonly_accepts_an_installed_satisfier(emerge_binary, tmp_path, solver, args):
    _, env = _scene(emerge_binary, tmp_path, installed_b=True)
    rc, out = _emerge(emerge_binary, env, "--pretend", *solver, *args)
    assert rc == 0, out
    rows = _rows(out)
    text = "\n".join(rows)
    assert "a-2" in text and "b-2" in text, out
    assert "requires all dependencies to be merged" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_buildpkgonly_still_refuses_an_uninstalled_dependency(
    emerge_binary, tmp_path, solver
):
    """Control: the child is not installed at all, so the dependency is unmet."""
    _, env = _scene(emerge_binary, tmp_path, installed_b=False)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--pretend",
        *solver,
        "--buildpkgonly",
        f"{CATEGORY}/a",
        f"{CATEGORY}/b",
    )
    assert rc == 1, out
    assert "--buildpkgonly requires all dependencies to be merged" in out, out
