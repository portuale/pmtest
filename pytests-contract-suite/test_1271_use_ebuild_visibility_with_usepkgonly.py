"""Backlog #1271: `--usepkgonly --use-ebuild-visibility=y` plans a visible binary.

Expected behaviour, from Portage 3.0.84 `_wrapped_select_pkg_highest_available_imp`
and `_equiv_ebuild_visible` (`lib/_emerge/depgraph.py`) and the atlas fixture
`g10_ebvis2`: with `--usepkgonly --use-ebuild-visibility=y`, a binary whose
same-version ebuild exists and is visible is planned, even though `--usepkgonly`
keeps ebuilds out of the candidate pool; the visibility question still asks the
repo. Without the flag the same binary is planned too (the control).
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "app-misc"


def _ebuild(repo, name, version, keywords="amd64"):
    pf = f"{name}-{version}"
    text = f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="{keywords}"\n'
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS={keywords}\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _packages_index(pkgdir, cpvs):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(cpvs)]
    for cpv in cpvs:
        name_version = cpv.split("/", 1)[1]
        name = name_version.rsplit("-", 1)[0]
        version = name_version.rsplit("-", 1)[1]
        fields = {
            "IUSE": "",
            "KEYWORDS": "amd64",
            "USE": "",
            "SLOT": "0",
            "REPO": "t1271",
            "CHOST": "",
            "DEPEND": "",
            "RDEPEND": "",
            "BDEPEND": "",
            "IDEPEND": "",
            "PDEPEND": "",
            "BUILD_ID": "",
            "BUILD_TIME": "0",
            "LICENSE": "",
            "PROPERTIES": "",
            "RESTRICT": "",
            "repository": "t1271",
        }
        lines = [
            f"CPV: {cpv}",
            "DEFINED_PHASES: -",
            f"DESCRIPTION: {name}-{version}",
            "EAPI: 8",
        ] + [f"{key}: {value}" for key, value in fields.items()]
        blocks.append("\n".join(lines) + "\n")
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(tmp_path, *, ebuild=True, binary_version="2", keywords="amd64"):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1271\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1271\n\n[t1271]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    if ebuild:
        _ebuild(repo, "foo", "2", keywords=keywords)
    write_repo_categories(repo)
    _packages_index(pkgdir, [f"{CATEGORY}/foo-{binary_version}"])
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
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "GENTOO_MIRRORS"):
        env.pop(key, None)
    return env


def _run(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr, [
        line for line in run.stdout.splitlines() if line.startswith("[")
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_usepkgonly_with_use_ebuild_visibility_plans_the_binary(
    emerge_binary, tmp_path, solver
):
    env = _scenario(tmp_path)
    rc, out, rows = _run(
        emerge_binary,
        env,
        "--usepkgonly",
        "--use-ebuild-visibility=y",
        *solver,
        "app-misc/foo",
    )
    assert rc == 0, out
    assert len(rows) == 1 and rows[0].startswith("[binary") and "app-misc/foo-2" in rows[0], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_usepkgonly_without_the_flag_still_plans_the_binary(
    emerge_binary, tmp_path, solver
):
    """Opposite: the plain `--usepkgonly` path keeps working."""
    env = _scenario(tmp_path)
    rc, out, rows = _run(emerge_binary, env, "--usepkgonly", *solver, "app-misc/foo")
    assert rc == 0, out
    assert len(rows) == 1 and rows[0].startswith("[binary") and "app-misc/foo-2" in rows[0], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_use_ebuild_visibility_still_refuses_without_a_visible_ebuild(
    emerge_binary, tmp_path, solver
):
    """Opposite: a binary with no ebuild is rejected with the flag on."""
    env = _scenario(tmp_path, ebuild=False)
    rc, out, rows = _run(
        emerge_binary,
        env,
        "--usepkgonly",
        "--use-ebuild-visibility=y",
        *solver,
        "app-misc/foo",
    )
    assert rc == 1, out
    assert not any("app-misc/foo-2" in row for row in rows), out
