"""Backlog #1244: a binary's build-time dependency is optional.

A binary package is already built and works without its build dependencies.
With `--with-bdeps=y` a missing or masked `DEPEND` of a binary must not abort
the run: Portage 3.0.84 installs the binary (`_emerge/depgraph.py`,
`_add_pkg_deps` marks a built package's build-time deps optional and
`_add_dep` ignores an unsatisfied optional dep; fixture `g7_bindeps`).
An existing build dependency is still pulled in, and with bdeps off nothing is.
"""

import hashlib
import subprocess

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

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
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS={keys.get('KEYWORDS', 'amd64')}\nSLOT=0\n"
        + "".join(f"{k}={v}\n" for k, v in keys.items() if k != "KEYWORDS")
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario_with_dep(emerge_binary, tmp_path, dep, masked=False):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _pkg(repo, "b", DEPEND=dep)
    if masked:
        dep_pkg = dep.split("/", 1)[1]
        _pkg(repo, dep_pkg, KEYWORDS="~x86")
    elif dep.endswith("t"):
        _pkg(repo, "t")
    write_repo_categories(repo)
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps", f"={B}-1"
    )
    assert rc == 0, out
    return root, env


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "options", [["--usepkg"], ["--usepkgonly"]], ids=["usepkg", "usepkgonly"]
)
def test_a_missing_binary_build_dep_does_not_abort(
    emerge_binary, tmp_path, solver, options
):
    _, env = _scenario_with_dep(emerge_binary, tmp_path, f"{CATEGORY}/nope")
    rc, out = _emerge(
        emerge_binary, env, "--pretend", *solver, *options, "--with-bdeps=y", B
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("b-1" in r and r.startswith("[binary") for r in rows), out
    assert "nope" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_masked_binary_build_dep_does_not_abort(emerge_binary, tmp_path, solver):
    _, env = _scenario_with_dep(
        emerge_binary, tmp_path, f"{CATEGORY}/t", masked=True
    )
    rc, out = _emerge(
        emerge_binary,
        env,
        "--pretend",
        *solver,
        "--usepkg",
        "--with-bdeps=y",
        B,
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("b-1" in r and r.startswith("[binary") for r in rows), out
    assert "have been masked" not in out, out
    assert "masked by:" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_an_existing_binary_build_dep_is_still_pulled_in(
    emerge_binary, tmp_path, solver
):
    """Control: the control step of `g7_bindeps` plans the available build dep."""
    _, env = _scenario_with_dep(emerge_binary, tmp_path, f"{CATEGORY}/t")
    rc, out = _emerge(
        emerge_binary, env, "--pretend", *solver, "--usepkg", "--with-bdeps=y", B
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("t-1" in r and r.startswith("[ebuild") for r in rows), out
    assert any("b-1" in r and r.startswith("[binary") for r in rows), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_with_bdeps_n_still_leaves_the_build_dep_out(
    emerge_binary, tmp_path, solver
):
    """Control: bdeps off already worked and stays as it was."""
    _, env = _scenario_with_dep(emerge_binary, tmp_path, f"{CATEGORY}/nope")
    rc, out = _emerge(
        emerge_binary,
        env,
        "--pretend",
        *solver,
        "--usepkg",
        "--with-bdeps=n",
        B,
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("b-1" in r and r.startswith("[binary") for r in rows), out
    assert "nope" not in out, out
