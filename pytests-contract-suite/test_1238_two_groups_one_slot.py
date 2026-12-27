"""Backlog #1238: `|| ( b ) || ( b:1 )` installs one slot of `b`.

Expected behaviour, from the charter's health property "no slot holds two
packages" and PMS dependency satisfaction: both groups can be satisfied by
the single package `b-1` in slot 1, so installing `b-2` as well adds a
package nothing needs. Portage 3.0.84 and the atlas `g6_minor` fixture
(2026-12-24) merge only `b-1` and `a-1`.

Temporary roots and a generated repository. The oracle is the exit status
and the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, category, name, slot="0", rdepend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg = repo / category / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path, rdepend):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1238\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1238\n\n[t1238]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "dev-libs", "a-1", rdepend=rdepend)
    _ebuild(repo, "dev-libs", "b-1", slot="1")
    _ebuild(repo, "dev-libs", "b-2", slot="2")
    write_repo_categories(repo)
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(run):
    return [line for line in run.stdout.splitlines() if line.startswith("[")]


def _solver_param(solver):
    if not solver:
        return pytest.param(solver, id="default")
    return pytest.param(
        solver,
        id="pubgrub",
        marks=pytest.mark.xfail(
            strict=False,
            reason="pubgrub bridge does not apply minimize_children to chosen atoms (solver_bridge, outside the R1 lane)",
        ),
    )


@pytest.mark.parametrize(
    "solver",
    [_solver_param([]), _solver_param(["--solver=pubgrub"])],
)
def test_bare_and_slotted_group_install_one_slot(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, "|| ( dev-libs/b ) || ( dev-libs/b:1 )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "dev-libs/a"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "dev-libs/b-1" in rows and "dev-libs/a-1" in rows, out
    assert "dev-libs/b-2" not in rows, out


@pytest.mark.parametrize(
    "solver",
    [_solver_param([]), _solver_param(["--solver=pubgrub"])],
)
def test_plain_atoms_still_use_one_slot(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, "dev-libs/b dev-libs/b:1")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "dev-libs/a"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "dev-libs/b-1" in rows and "dev-libs/a-1" in rows, out
    assert "dev-libs/b-2" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_two_explicit_slots_still_install_both(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, "|| ( dev-libs/b:1 ) || ( dev-libs/b:2 )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "dev-libs/a"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "dev-libs/b-1" in rows and "dev-libs/b-2" in rows, out
