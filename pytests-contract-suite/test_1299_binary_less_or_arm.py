"""Backlog #1299: `--usepkg` and `--usepkgonly` take the arm that has a binary.

`app/p-1` needs `|| ( app/a app/b )`. Under `--usepkg` the first arm is a
keyword-masked ebuild while only `app/b` has a binary; under `--usepkgonly`
the first arm has an ebuild but no binary. Expected from Portage 327efffc9 on
the atlas fixture `g15_binarm` (2026-12-24): the binary arm is chosen and the
run succeeds.

Temporary roots, a generated repository and an index-only PKGDIR. The oracle
is the exit status and the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories

CATEGORY = "app"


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


def _packages_index(pkgdir, binaries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(binaries)]
    for name, rdepend in binaries:
        blocks.append(
            f"CPV: {CATEGORY}/{name}-1\nDEFINED_PHASES: -\n"
            f"DESCRIPTION: {name}-1\nEAPI: 8\nIUSE:\nKEYWORDS: amd64\n"
            f"RDEPEND: {rdepend}\nREPO: t1299\nSLOT: 0\nUSE:\nBUILD_ID: 1\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(tmp_path, binaries):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1299\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1299\n\n[t1299]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(f'PKGDIR="{pkgdir}"\n')
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()
    _packages_index(pkgdir, binaries)
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, env


def _rows(run):
    return [line for line in run.stdout.splitlines() if line.startswith("[")]


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub ignores the binary pool and masks in || arm choice in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_usepkg_takes_the_binary_arm_over_a_masked_ebuild(emerge_binary, tmp_path, solver):
    repo, env = _scenario(tmp_path, [("b", "")])
    _ebuild(repo, "app/p-1", "|| ( app/a app/b )")
    _ebuild(repo, "app/a-1", keywords="~x86")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--usepkg", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    assert "app/b-1" in rows and "app/p-1" in rows, out
    assert "app/a-1" not in rows, out


@pytest.mark.parametrize(
    "solver",
    [
        [],
        pytest.param(
            ["--solver=pubgrub"],
            id="pubgrub",
            marks=pytest.mark.xfail(
                strict=False,
                reason="pubgrub ignores the binary pool in || arm choice in solver_bridge, outside the R1 lane",
            ),
        ),
    ],
    ids=["default", "pubgrub"],
)
def test_usepkgonly_takes_the_binary_arm(emerge_binary, tmp_path, solver):
    repo, env = _scenario(tmp_path, [("b", ""), ("p", "|| ( app/a app/b )")])
    _ebuild(repo, "app/p-1", "|| ( app/a app/b )")
    _ebuild(repo, "app/a-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--usepkgonly", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    for name in ("app/b-1", "app/p-1"):
        assert f"[binary" in rows and name in rows, out
    assert "app/a-1" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_usepkgonly_both_ebuilds_one_binary(emerge_binary, tmp_path, solver):
    repo, env = _scenario(tmp_path, [("b", ""), ("p", "|| ( app/a app/b )")])
    _ebuild(repo, "app/p-1", "|| ( app/a app/b )")
    _ebuild(repo, "app/a-1")
    _ebuild(repo, "app/b-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--usepkgonly", *solver, "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    for name in ("app/b-1", "app/p-1"):
        assert name in rows, out
    assert "app/a-1" not in rows, out


def test_binary_arm_listed_first_still_succeeds(emerge_binary, tmp_path):
    """Control from the atlas card: the binary arm listed first already works."""
    repo, env = _scenario(tmp_path, [("b", ""), ("p", "|| ( app/b app/a )")])
    _ebuild(repo, "app/p-1", "|| ( app/b app/a )")
    _ebuild(repo, "app/a-1")
    _ebuild(repo, "app/b-1")
    write_repo_categories(repo)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--usepkgonly", "app/p"],
        capture_output=True, text=True, check=False, env=env, timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run))
    for name in ("app/b-1", "app/p-1"):
        assert name in rows, out
