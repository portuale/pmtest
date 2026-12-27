"""Backlog #1300: a virtual arm whose dependency needs a masked flag is not taken.

`app/p-1` needs `|| ( virtual/v app/a )` and `virtual/v-1` needs `app/b[x]`
while `x` is in `use.mask`. The broken virtual arm must lose to `app/a`.
Expected from Portage 327efffc9 on the atlas fixture `g15_virtarm`
(2026-12-24). The virtual arm expansion from backlog #1287 already made this
case pass; this pins the shape.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend="", iuse=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\nIUSE="{iuse}"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"IUSE={iuse}\nKEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1300\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1300\n\n[t1300]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    profile = cfg / "etc/portage/profile"
    profile.mkdir(parents=True)
    (profile / "use.mask").write_text("x\n")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, env


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub does not expand a non-installed virtual arm or apply use.mask there in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_virtual_arm_with_a_masked_flag_loses(emerge_binary, tmp_path, solver):
    repo, env = _scenario(tmp_path)
    _ebuild(repo, "app/a-1")
    _ebuild(repo, "app/b-1", iuse="x")
    _ebuild(repo, "virtual/v-1", "app/b[x]")
    _ebuild(repo, "app/p-1", "|| ( virtual/v app/a )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/a-1" in rows and "app/p-1" in rows, out
    assert "virtual/v-1" not in rows and "app/b-1" not in rows, out


def test_available_virtual_arm_still_wins_when_its_dependency_fits(emerge_binary, tmp_path):
    """Opposite: with the flag unmasked the virtual arm is taken."""
    repo, env = _scenario(tmp_path)
    (tmp_path / "cfg/etc/portage/profile/use.mask").write_text("")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE="x"\n'
    )
    _ebuild(repo, "app/a-1")
    _ebuild(repo, "app/b-1", iuse="x")
    _ebuild(repo, "virtual/v-1", "app/b[x]")
    _ebuild(repo, "app/p-1", "|| ( virtual/v app/a )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "virtual/v-1" in rows and "app/p-1" in rows, out
    assert "app/b-1" in rows, out
