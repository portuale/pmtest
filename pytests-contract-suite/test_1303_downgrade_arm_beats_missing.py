"""Backlog #1303: a downgrade arm beats a missing package.

`app/p-1` needs `app/q` and `|| ( app/missing <app/a-2 )`. `app/q` pulls the
newest `app/a-2`, so the `<app/a-2` arm is demoted by the downgrade guard;
it must still rank above the missing arm and downgrade to `app/a-1`.
Expected from Portage 327efffc9 on the atlas fixture `g15_demoted`
(2026-12-24).

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path, rdepend):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1303\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1303\n\n[t1303]\nlocation = {repo}\n"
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
    _ebuild(repo, "app/a-1")
    _ebuild(repo, "app/a-2")
    _ebuild(repo, "app/q-1", "app/a")
    _ebuild(repo, "app/p-1", rdepend)
    write_repo_categories(repo)
    return env


def _rows(run):
    return "".join(line for line in run.stdout.splitlines() if line.startswith("["))


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_demoted_downgrade_arm_beats_a_missing_arm(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, "app/q || ( app/missing <app/a-2 )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run)
    for name in ("app/a-1", "app/q-1", "app/p-1"):
        assert name in rows, out
    assert "app/a-2" not in rows, out


def test_only_downgrade_arm_still_succeeds(emerge_binary, tmp_path):
    """Control from the atlas card: without the missing arm it already works."""
    env = _scenario(tmp_path, "app/q || ( <app/a-2 )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run)
    for name in ("app/a-1", "app/q-1", "app/p-1"):
        assert name in rows, out


def test_downgrade_arm_listed_first_still_succeeds(emerge_binary, tmp_path):
    """Opposite order: the downgrade arm first already worked and keeps working."""
    env = _scenario(tmp_path, "app/q || ( <app/a-2 app/missing )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run)
    for name in ("app/a-1", "app/q-1", "app/p-1"):
        assert name in rows, out


def test_a_missing_arm_alone_still_fails(emerge_binary, tmp_path):
    """Opposite: with no available arm the missing package is reported."""
    env = _scenario(tmp_path, "app/q || ( app/missing app/missing2 )")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode != 0, out
    assert "app/missing" in out, out
