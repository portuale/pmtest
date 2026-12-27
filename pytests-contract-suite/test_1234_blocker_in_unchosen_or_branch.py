"""Backlog #1234: a blocker in an unchosen `||` arm does not hold back another slot.

Expected from Portage 327efffc9 and 3.0.84 on atlas fixture `g5_greedy_or`
(2026-12-24): with `dev-libs/a-1` (slot 1) and `dev-libs/x` installed,
`--update dev-libs/a` plans both `dev-libs/a-1.1` (slot 1) and `dev-libs/a-2`
(slot 2). `a-2` depends on `|| ( x ( y !a:1 ) )`; the `!a:1` sits in the arm
that is not chosen, so it must not stop the slot-1 update. When the blocker is
in the chosen arm, the old slot is still removed.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, name, slot="0", rdepend=""):
    package, _version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, slot="0"):
    package, version = name.rsplit("-", 1)
    vdb = root / "var/db/pkg/dev-libs" / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", "dev-libs"),
        ("PF", f"{package}-{version}"),
        ("SLOT", slot),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("RDEPEND", ""),
        ("repository", "t1234"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path, dep, installed=("a-1", "x-1")):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1234\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1234\n\n[t1234]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "a-1", slot="1")
    _ebuild(repo, "a-1.1", slot="1")
    _ebuild(repo, "a-2", slot="2", rdepend=dep)
    _ebuild(repo, "x-1")
    _ebuild(repo, "y-1")
    _installed(root, "a-1", slot="1")
    for name in installed:
        if name != "a-1":
            _installed(root, name)
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    write_repo_categories(repo)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(stdout):
    return "".join(line for line in stdout.splitlines() if line.startswith("["))


def _run(emerge_binary, env, args):
    return subprocess.run(
        [str(emerge_binary), "--pretend", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub keeps the blocker of an unchosen || arm in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_blocker_in_unchosen_arm_does_not_stop_the_slot_update(
    emerge_binary, tmp_path, solver
):
    env = _scenario(
        tmp_path, "|| ( dev-libs/x ( dev-libs/y !dev-libs/a:1 ) )", ("x-1",)
    )
    run = _run(emerge_binary, env, [*solver, "--update", "dev-libs/a"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/a-1.1" in rows, out
    assert "dev-libs/a-2" in rows, out
    assert "[blocks" not in rows and "[uninstall" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_control_without_blocker_updates_both_slots(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, "|| ( dev-libs/x dev-libs/y )", ("x-1",))
    run = _run(emerge_binary, env, [*solver, "--update", "dev-libs/a"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/a-1.1" in rows, out
    assert "dev-libs/a-2" in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_control_blocker_in_the_chosen_arm_still_removes_the_old_slot(
    emerge_binary, tmp_path, solver
):
    env = _scenario(
        tmp_path,
        "|| ( ( dev-libs/y !dev-libs/a:1 ) dev-libs/x )",
        ("x-1", "y-1"),
    )
    run = _run(emerge_binary, env, [*solver, "--update", "dev-libs/a"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/a-2" in rows, out
    assert "dev-libs/a-1.1" not in rows, out
    assert "[uninstall" in rows and "dev-libs/a-1" in rows, out
    assert "[blocks" in rows, out
