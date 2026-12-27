"""Backlog #1245: a blocker in a binary's `DEPEND` is ignored.

With `--with-bdeps=y` the build-time dependency keys of a binary are optional
throughout: Portage 3.0.84 skips a blocker that came from a built package's
optional build-time dependency (`_emerge/depgraph.py`, `_add_pkg_dep_string`
skips blockers with `dep_priority.optional`; `_add_pkg_deps` sets
`optional=(pkg.built or ...)` for `DEPEND`/`BDEPEND`; fixture `g7_bindeps`).
A blocker in `RDEPEND` and a source build's `DEPEND` blocker are not optional.
"""

import hashlib
import subprocess

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

C = f"{CATEGORY}/c"
X = f"{CATEGORY}/x"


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
        + "".join(f"{k}={v}\n" for k, v in keys.items())
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario_with_x(emerge_binary, tmp_path, blocker_key):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _pkg(repo, "x")
    _pkg(repo, "c", **{blocker_key: f"!{CATEGORY}/x"})
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--nodeps", "--oneshot", f"={X}-1")
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{X}\n")
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps", f"={C}-1"
    )
    assert rc == 0, out
    return root, env


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize("key", ["DEPEND", "BDEPEND"])
def test_a_binary_build_time_blocker_is_ignored(
    emerge_binary, tmp_path, solver, key
):
    _, env = _scenario_with_x(emerge_binary, tmp_path, key)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--pretend",
        *solver,
        "--usepkg",
        "--with-bdeps=y",
        C,
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("c-1" in r and r.startswith("[binary") for r in rows), out
    assert "[blocks" not in out, out
    assert "cannot be installed at the same time" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_binary_runtime_blocker_still_applies(emerge_binary, tmp_path, solver):
    """Control: a blocker in a binary's `RDEPEND` is not optional."""
    _, env = _scenario_with_x(emerge_binary, tmp_path, "RDEPEND")
    rc, out = _emerge(emerge_binary, env, "--pretend", *solver, "--usepkg", C)
    assert rc == 1, out
    assert "[blocks" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_source_build_depend_blocker_still_applies(emerge_binary, tmp_path, solver):
    """Control: a source build needs its `DEPEND`; the blocker is not optional."""
    root, env = _scenario_with_x(emerge_binary, tmp_path, "DEPEND")
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--pretend",
        *solver,
        "--usepkg=n",
        "--with-bdeps=y",
        C,
    )
    assert rc == 1, out
    assert "[blocks" in out, out
