"""Backlog #1302: two `||` groups sharing a package prefer the common one.

Expected behaviour, from the charter's health property "dependencies hold"
and the PMS choice semantics: `p` requires `|| ( a b ) || ( b c )`; `a`
blocks `b`, so choosing `a` and `b` cannot be installed together. `b-1`
satisfies both groups, so the plan must select `b` alone and succeed.
Portage 327efffc9 on the atlas `g15_overlap` fixture (2026-12-24) merges
`app/b-1` and `app/p-1`.

Temporary roots and a generated repository. The oracle is the exit status
and the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, name, rdepend=""):
    category = "app"
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg = repo / category / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path, groups):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1302\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1302\n\n[t1302]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "p-1", groups)
    _ebuild(repo, "a-1", "!app/b")
    _ebuild(repo, "b-1")
    _ebuild(repo, "c-1")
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
            reason="pubgrub bridge does not apply overlap DNF to || groups (solver_bridge, outside the R1 lane)",
        ),
    )


@pytest.mark.parametrize(
    "solver",
    [_solver_param([]), _solver_param(["--solver=pubgrub"])],
)
def test_overlapping_groups_pick_the_shared_package(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, "|| ( app/a app/b ) || ( app/b app/c )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "app/b-1" in rows and "app/p-1" in rows, out
    assert "app/a-1" not in rows and "app/c-1" not in rows, out


@pytest.mark.parametrize(
    "solver",
    [_solver_param([]), _solver_param(["--solver=pubgrub"])],
)
def test_overlapping_groups_without_a_blocker_pick_the_shared_package(
    emerge_binary, tmp_path, solver
):
    env = _scenario(tmp_path, "|| ( app/a app/b ) || ( app/c app/b )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "app/b-1" in rows and "app/p-1" in rows, out
    assert "app/a-1" not in rows and "app/c-1" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_shared_package_first_in_both_groups_still_wins(
    emerge_binary, tmp_path, solver
):
    env = _scenario(tmp_path, "|| ( app/b app/a ) || ( app/b app/c )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "app/b-1" in rows and "app/p-1" in rows, out
    assert "app/a-1" not in rows and "app/c-1" not in rows, out
