"""Backlog #1288: a `package.provided` arm satisfies its `||` group.

`|| ( app/a app/b )` with `app/b-1` listed in `package.provided` merged
`app/a`, and `|| ( app/a app/zz )` with `app/zz-1` provided did the same.
Expected from Portage 327efffc9 on the atlas fixture `g15_provided`
(2026-12-24): a provided package satisfies the atom (and the group), so no
other arm is merged.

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


def _scenario(tmp_path, provided=()):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1288\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1288\n\n[t1288]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    if provided:
        profile = cfg / "etc/portage/profile"
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "package.provided").write_text("".join(f"{p}\n" for p in provided))
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, root, env


def test_provided_second_arm_satisfies_the_group(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "|| ( app/a app/b )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/p-1" in rows, out
    assert "app/a-1" not in rows, out
    assert "app/b-1" not in rows, out


def test_provided_arm_not_in_the_tree_satisfies_the_group(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path, provided=("app/b-1", "app/zz-1"))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "|| ( app/a app/zz )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/p-1" in rows, out
    assert "app/a-1" not in rows, out


def test_pubgrub_honours_a_provided_or_arm(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "|| ( app/a app/b )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=pubgrub", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/p-1" in rows, out
    assert "app/a-1" not in rows, out



@pytest.mark.parametrize("solver", ["portage", "pubgrub"])
@pytest.mark.parametrize("flag, planned", [("on", []), ("off", ["app/a-1"])])
def test_a_provided_arm_behind_a_flag(emerge_binary, tmp_path, solver, flag, planned):
    repo, _root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "|| ( on? ( app/b ) app/a )")
    ebuild = repo / "app/p/p-1.ebuild"
    default = "+on" if flag == "on" else "on"
    ebuild.write_text(ebuild.read_text() + f'IUSE="{default}"\n')
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", f"--solver={solver}", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert [c for c in ("app/a-1", "app/b-1") if any(c in r for r in rows)] == planned, out


@pytest.mark.parametrize("solver", ["portage", "pubgrub"])
@pytest.mark.parametrize("dep", ["on? ( app/b ) app/a", "app/a on? ( app/b )"])
def test_an_arm_that_is_switched_off_satisfies_nothing(emerge_binary, tmp_path, solver, dep):
    """PMS 8.2.3: the group is met by one of the arms that apply."""
    repo, _root, env = _scenario(tmp_path, provided=())
    for name in "ab":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", f"|| ( {dep} )")
    ebuild = repo / "app/p/p-1.ebuild"
    ebuild.write_text(ebuild.read_text() + 'IUSE="on"\n')
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", f"--solver={solver}", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "app/a-1" in run.stdout and "app/b-1" not in run.stdout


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
        ("repository", "t1288"),
    ):
        (vdb / key).write_text(value + "\n")


def test_depclean_drops_a_group_whose_arm_is_provided(emerge_binary, tmp_path):
    """Portage removes app/a: the provided arm satisfies the group, so it is no reason to keep app/a."""
    repo, root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    dep = "|| ( app/a app/b )"
    _ebuild(repo, "app/p", dep)
    _installed(root, "app/a-1")
    _installed(root, "app/p-1", dep)
    (root / "var/lib/portage/world").write_text("app/p\n")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages: =app/a-1" in run.stdout, out


def test_depclean_keeps_an_arm_when_no_provided_arm_matches(emerge_binary, tmp_path):
    """Opposite: a provided package outside the group does not satisfy it."""
    repo, root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    dep = "|| ( app/a app/c )"
    _ebuild(repo, "app/p", dep)
    _installed(root, "app/a-1")
    _installed(root, "app/p-1", dep)
    (root / "var/lib/portage/world").write_text("app/p\n")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "All selected packages" not in run.stdout, out


def test_a_plain_provided_dependency_is_still_dropped(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "app/b")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/p-1" in rows, out
    assert "app/b-1" not in rows, out


def test_provided_package_does_not_satisfy_another_arm(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path, provided=("app/b-1",))
    for name in "abc":
        _ebuild(repo, f"app/{name}")
    _ebuild(repo, "app/p", "|| ( app/a app/c )")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    assert "app/a-1" in rows and "app/p-1" in rows, out
    assert "app/c-1" not in rows, out
