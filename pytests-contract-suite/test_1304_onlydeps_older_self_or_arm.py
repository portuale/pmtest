"""Backlog #1304: `--onlydeps` of a package whose `||` names an older self takes it.

Expected from Portage 327efffc9 on atlas fixture `g15_orbatch3`
(2026-12-24): `app/p-2` has `DEPEND="|| ( <app/p-2 app/missing )"` and
`app/p-1` is in the tree. `--pretend --onlydeps app/p` resolves the target's
dependencies, picks the satisfiable `<app/p-2` arm (that is `app/p-1`) and
merges `app/p-1`, leaving out the requested `app/p-2`. An ordinary OR arm is
still taken.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, name, depend=""):
    package, _version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\n'
    )
    pkg = repo / "app" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"DEPEND={depend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _env(tmp_path, dep, extra=()):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1304\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1304\n\n[t1304]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "p-1")
    _ebuild(repo, "p-2", depend=dep)
    for name in extra:
        _ebuild(repo, name)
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
                reason="pubgrub drops the older-self arm under --onlydeps in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_onlydeps_takes_the_older_self_arm(emerge_binary, tmp_path, solver):
    env = _env(tmp_path, "|| ( <app/p-2 app/missing )")
    run = _run(emerge_binary, env, [*solver, "--onlydeps", "app/p"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "app/p-1" in rows, out
    assert "app/p-2" not in rows, out
    assert "app/missing" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_control_onlydeps_takes_an_ordinary_or_arm(emerge_binary, tmp_path, solver):
    env = _env(tmp_path, "|| ( app/other app/missing )", ("other-1",))
    run = _run(emerge_binary, env, [*solver, "--onlydeps", "app/p"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "app/other-1" in rows, out
    assert "app/missing" not in out, out
