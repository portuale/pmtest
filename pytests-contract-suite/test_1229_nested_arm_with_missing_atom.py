"""Backlog #1229: a `||` arm with one satisfiable atom of two is not selected.

`p-2` depends on a missing package, so `p-1` must be used; its
`|| ( ( x missing ) y )` group must take `y` because the first arm needs
every atom. Expected from Portage 3.0.84 on the atlas fixture `g4_similar`
(2026-12-24) and from PMS dependency semantics: a conjunction alternative is
satisfiable only when all its atoms are.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend="", keywords="amd64"):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="{keywords}"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS={keywords}\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1229\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1229\n\n[t1229]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, env


def _rows(run):
    return "".join(line for line in run.stdout.splitlines() if line.startswith("["))


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub does not retry an older version over a missing dependency in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_older_package_takes_the_satisfiable_arm(emerge_binary, tmp_path, solver):
    repo, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/p-2", "dev-libs/missing")
    _ebuild(repo, "dev-libs/p-1", "|| ( ( dev-libs/x dev-libs/missing ) dev-libs/y )")
    _ebuild(repo, "dev-libs/x-1")
    _ebuild(repo, "dev-libs/y-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "dev-libs/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run)
    assert "dev-libs/y-1" in rows and "dev-libs/p-1" in rows, out
    assert "dev-libs/p-2" not in rows, out
    assert "dev-libs/x-1" not in rows, out


def test_dependent_first_arm_order_still_succeeds(emerge_binary, tmp_path):
    """Control from the atlas card: the satisfiable arm first works too."""
    repo, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/p-2", "dev-libs/missing")
    _ebuild(repo, "dev-libs/p-1", "|| ( dev-libs/y ( dev-libs/x dev-libs/missing ) )")
    _ebuild(repo, "dev-libs/x-1")
    _ebuild(repo, "dev-libs/y-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "dev-libs/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run)
    assert "dev-libs/y-1" in rows and "dev-libs/p-1" in rows, out
    assert "dev-libs/x-1" not in rows, out


def test_a_missing_first_arm_alone_still_fails(emerge_binary, tmp_path):
    """Opposite: with no satisfiable arm the missing atom is still reported."""
    repo, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/p-1", "|| ( ( dev-libs/x dev-libs/missing ) )")
    _ebuild(repo, "dev-libs/x-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "dev-libs/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode != 0, out
    assert "dev-libs/missing" in out, out
