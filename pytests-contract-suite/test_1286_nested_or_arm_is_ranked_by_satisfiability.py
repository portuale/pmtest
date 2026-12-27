"""Backlog #1286: a `||` arm holding a nested `||` is ranked by whether it can be satisfied.

Another arm of the outer group is merged (and `--depclean` keeps the wrong
installed packages) because the nested `||` inside an arm was flattened as
plain atoms instead of being resolved before the arm is ranked. Expected from
Portage 327efffc9 on the atlas fixtures `g15_orbatch` and `g15_depclean`
(2026-12-24) and from PMS dependency semantics: an `||` group is satisfied by
one of its alternatives, evaluated recursively.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend=""):
    category, package = cp.split("/")
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-1"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-1\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cpv, rdepend=""):
    category, package_version = cpv.split("/")
    package, version = package_version.rsplit("-", 1)
    vdb = root / "var/db/pkg" / category / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", f"{package}-{version}"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("RDEPEND", rdepend),
        ("repository", "t1286"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1286\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1286\n\n[t1286]\nlocation = {repo}\n"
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
    return repo, root, env


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_nested_or_arm_is_taken_when_satisfiable(emerge_binary, tmp_path, solver):
    repo, _root, env = _scenario(tmp_path)
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "|| ( ( || ( app/missing app/a ) app/b ) app/c )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    for name in ("app/a-1", "app/b-1", "app/p-1"):
        assert name in rows, out
    assert "app/c-1" not in rows, out
    assert "app/missing" not in out, out


def test_flat_or_still_takes_the_first_available_arm(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path)
    _ebuild(repo, "app/c")
    _ebuild(repo, "app/p", "|| ( app/missing app/c )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/c-1" in rows and "app/p-1" in rows, out
    assert "app/missing" not in out, out


def test_depclean_keeps_the_nested_arm_that_is_installed(emerge_binary, tmp_path):
    repo, root, env = _scenario(tmp_path)
    for name in "abcd":
        _ebuild(repo, f"app/{name}")
    dep = "|| ( ( app/a || ( app/b app/c ) ) app/d )"
    _ebuild(repo, "app/p", dep)
    for cpv in ("app/a-1", "app/b-1", "app/d-1"):
        _installed(root, cpv)
    _installed(root, "app/p-1", dep)
    (root / "var/lib/portage/world").write_text("app/p\n")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =app/d-1" in run.stdout, out
    assert "=app/a-1" not in out and "=app/b-1" not in out, out


def test_depclean_flat_control_keeps_both_arm_members(emerge_binary, tmp_path):
    repo, root, env = _scenario(tmp_path)
    for name in "abcd":
        _ebuild(repo, f"app/{name}")
    dep = "|| ( ( app/a app/b ) app/d )"
    _ebuild(repo, "app/p", dep)
    for cpv in ("app/a-1", "app/b-1", "app/d-1"):
        _installed(root, cpv)
    _installed(root, "app/p-1", dep)
    (root / "var/lib/portage/world").write_text("app/p\n")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =app/d-1" in run.stdout, out
