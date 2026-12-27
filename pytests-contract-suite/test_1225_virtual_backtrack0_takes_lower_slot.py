"""Backlog #1225: `--backtrack=0` takes a satisfiable lower slot of a virtual.

Expected from Portage 3.0.84 on atlas fixture `g3_virt2` (2026-12-24):
`virtual/v-1` (slot 1) needs `dev-libs/old`, `virtual/v-2` (slot 2) needs the
missing `dev-libs/nothere`. With `--backtrack=0` Portage picks `virtual/v-1`
without a retry; an explicit `=virtual/v-2` still fails.

Temporary roots and a generated repository. The oracle is the exit status, the
merge rows and the missing-ebuild message.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, slot="0", rdepend=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="{slot}"\n'
        f'KEYWORDS="amd64"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1225\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1225\n\n[t1225]\nlocation = {repo}\n"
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


def _scenario_virtuals(tmp_path, *, slots):
    repo, root, env = _scenario(tmp_path)
    _ebuild(repo, "app-misc/p-1", rdepend="virtual/v")
    if slots:
        _ebuild(repo, "virtual/v-1", slot="1", rdepend="dev-libs/old")
        _ebuild(repo, "virtual/v-2", slot="2", rdepend="dev-libs/nothere")
    else:
        _ebuild(repo, "virtual/v-1", rdepend="dev-libs/old")
        _ebuild(repo, "virtual/v-2", rdepend="dev-libs/nothere")
    _ebuild(repo, "dev-libs/old-1")
    write_repo_categories(repo)
    return repo, root, env


def _rows(stdout):
    return "".join(line for line in stdout.splitlines() if line.startswith("["))


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub does not rank a plain virtual by its dependency in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_backtrack0_picks_the_satisfiable_lower_slot(emerge_binary, tmp_path, solver):
    _repo, _root, env = _scenario_virtuals(tmp_path, slots=True)
    run = subprocess.run(
        [
            str(emerge_binary),
            "--pretend",
            "--backtrack=0",
            *solver,
            "app-misc/p",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/old-1" in rows, out
    assert "virtual/v-1" in rows, out
    assert "app-misc/p-1" in rows, out
    assert "virtual/v-2" not in rows, out
    assert "dev-libs/nothere" not in out, out


def test_backtrack0_same_slot_highest_unsatisfiable_still_fails(emerge_binary, tmp_path):
    """Portage 3.0.84 `g3_virt2` run 0: versions sharing one slot collapse to the
    highest, whose missing dependency fails with `--backtrack=0`."""
    _repo, _root, env = _scenario_virtuals(tmp_path, slots=False)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--backtrack=0", "app-misc/p"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode != 0, out
    assert "dev-libs/nothere" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_explicit_highest_slot_atom_still_reports_the_missing_ebuild(
    emerge_binary, tmp_path, solver
):
    """Portage 3.0.84 `g3_virt2` run 6: an explicit `=virtual/v-2` atom is not
    redirected to the lower slot."""
    _repo, _root, env = _scenario_virtuals(tmp_path, slots=True)
    run = subprocess.run(
        [
            str(emerge_binary),
            "--pretend",
            "--backtrack=0",
            *solver,
            "=virtual/v-2",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode != 0, out
    assert "there are no ebuilds to satisfy" in out, out
    assert "dev-libs/nothere" in out, out
