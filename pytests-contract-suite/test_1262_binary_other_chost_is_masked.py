"""Backlog #1262: `--usepkgonly` refuses a binary built for another CHOST.

Expected behaviour, from Portage 3.0.84 `Package._eval_masks` / `_eval_visibility`
(`lib/_emerge/Package.py`) and `config._accept_chost` (the CHOST mask) and the
atlas fixture `g10_chost`: `make.conf` sets CHOST=x86_64-pc-linux-gnu, the
binary `dev-libs/a-2` records CHOST=aarch64-unknown-linux-gnu, so Portage masks
the binary by CHOST and aborts with `masked by: CHOST: aarch64-unknown-linux-gnu`.
A matching-CHOST binary is planned (the control), and `--usepkg` with a visible
ebuild at a-1 still plans the ebuild.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"
CHOST = "x86_64-pc-linux-gnu"
OTHER_CHOST = "aarch64-unknown-linux-gnu"


def _ebuild(repo, name, version):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _packages_index(pkgdir, entries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(entries)]
    for cpv, chost in entries:
        name_version = cpv.split("/", 1)[1]
        name = name_version.rsplit("-", 1)[0]
        version = name_version.rsplit("-", 1)[1]
        fields = {
            "IUSE": "",
            "KEYWORDS": "amd64",
            "USE": "",
            "SLOT": "0",
            "REPO": "t1262",
            "CHOST": chost,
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
            "repository": "t1262",
        }
        lines = [
            f"CPV: {cpv}",
            "DEFINED_PHASES: -",
            f"DESCRIPTION: {name}-{version}",
            "EAPI: 8",
        ] + [f"{key}: {value}" for key, value in fields.items()]
        blocks.append("\n".join(lines) + "\n")
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(tmp_path, binary_chost):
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
    (repo / "profiles/repo_name").write_text("t1262\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1262\n\n[t1262]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\nCHOST="{CHOST}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _ebuild(repo, "a", "1")
    write_repo_categories(repo)
    _packages_index(pkgdir, [("dev-libs/a-2", binary_chost)])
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
def test_usepkgonly_refuses_a_binary_for_another_chost(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, OTHER_CHOST)
    rc, out, rows = _run(emerge_binary, env, "--usepkgonly", *solver, "dev-libs/a")
    assert rc == 1, out
    assert not any("dev-libs/a-2" in row for row in rows), out
    assert "All binary packages that could satisfy" in out, out
    assert f"masked by: CHOST: {OTHER_CHOST}" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_matching_chost_binary_is_planned(emerge_binary, tmp_path, solver):
    """Opposite: the same binary built for the configured CHOST is planned."""
    env = _scenario(tmp_path, CHOST)
    rc, out, rows = _run(emerge_binary, env, "--usepkgonly", *solver, "dev-libs/a")
    assert rc == 0, out
    assert any(r.startswith("[binary") and "dev-libs/a-2" in r for r in rows), out
    assert "masked by:" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_usepkg_still_takes_the_ebuild_over_a_wrong_chost_binary(
    emerge_binary, tmp_path, solver
):
    """Opposite: with a visible ebuild at 1, `--usepkg` plans the ebuild."""
    env = _scenario(tmp_path, OTHER_CHOST)
    rc, out, rows = _run(emerge_binary, env, "--usepkg", *solver, "dev-libs/a")
    assert rc == 0, out
    assert len(rows) == 1 and rows[0].startswith("[ebuild") and "dev-libs/a-1" in rows[0], out
    assert "masked by:" not in out, out
