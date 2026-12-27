"""Backlog #1214: `--usepkg --rebuild-if-*` builds a package that must be
rebuilt from source instead of installing its binary.

Expected behaviour, from Portage 3.0.84 (`_emerge/depgraph.py`,
`_rebuild_config` and `_select_pkg_highest_available_imp`): a package that
needs a `--rebuild-if-*` rebuild is put in the rebuild list, and any built
package in that list (a binary or an installed instance) is skipped, so the
ebuild is merged. The fixtures are `g1_rb_binary` and `g4_rebuild_bin`
(2026-12-24).
"""

import hashlib
import os
import subprocess

import pytest

CATEGORY = "dev-libs"


def _ebuild(repo, name, depend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nRDEPEND="{depend}"\n'
    )
    pkg = repo / CATEGORY / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDEPEND={depend}\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={depend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, depend=""):
    package, version = name.rsplit("-", 1)
    vdb = root / "var/db/pkg" / CATEGORY / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", CATEGORY),
        ("PF", name),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("DEPEND", depend),
        ("RDEPEND", depend),
        ("USE", ""),
        ("repository", "t1214"),
    ):
        (vdb / key).write_text(value + "\n")


def _packages_index(pkgdir, binaries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(binaries)]
    for name, depend in binaries:
        package, version = name.rsplit("-", 1)
        blocks.append(
            f"CPV: {CATEGORY}/{name}\nDEFINED_PHASES: -\n"
            f"DEPEND: {depend}\nDESCRIPTION: {package}\nEAPI: 8\nIUSE:\n"
            f"KEYWORDS: amd64\nRDEPEND: {depend}\nREPO: t1214\nSLOT: 0\n"
            f"USE:\nBUILD_ID: 1\nBUILD_TIME: 1\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _env(tmp_path, ebuilds, installed, binaries, world):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1214\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1214\n\n[t1214]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()
    for name, depend in ebuilds:
        _ebuild(repo, name, depend)
    for name, depend in installed:
        _installed(root, name, depend)
    _packages_index(pkgdir, binaries)
    runtime = root / "var/lib/portage"
    runtime.mkdir(parents=True)
    (runtime / "world").write_text(world)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(pkgdir)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(env, emerge_binary, *args):
    result = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout, [
        line
        for line in result.stdout.splitlines()
        if line.startswith(("[ebuild", "[binary"))
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_new_binary_parent_is_built_from_source(emerge_binary, tmp_path, solver):
    env = _env(
        tmp_path,
        ebuilds=[("a-1", ""), ("b-1", f"{CATEGORY}/a")],
        installed=[],
        binaries=[("b-1", f"{CATEGORY}/a")],
        world="",
    )
    out, rows = _rows(
        env, emerge_binary, *solver, "--usepkg", "--rebuild-if-unbuilt", f"{CATEGORY}/b"
    )
    assert len(rows) == 2, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/a-1" in rows[0], out
    assert rows[1].startswith("[ebuild") and f"{CATEGORY}/b-1" in rows[1], out
    assert not any(r.startswith("[binary") for r in rows), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_new_binary_parent_without_the_flag_keeps_the_binary(
    emerge_binary, tmp_path, solver
):
    env = _env(
        tmp_path,
        ebuilds=[("a-1", ""), ("b-1", f"{CATEGORY}/a")],
        installed=[],
        binaries=[("b-1", f"{CATEGORY}/a")],
        world="",
    )
    out, rows = _rows(env, emerge_binary, *solver, "--usepkg", f"{CATEGORY}/b")
    assert len(rows) == 2, out
    assert rows[1].startswith("[binary") and f"{CATEGORY}/b-1" in rows[1], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_new_binary_parent_of_a_built_upgrade_is_built_from_source(
    emerge_binary, tmp_path, solver
):
    env = _env(
        tmp_path,
        ebuilds=[("c-1", ""), ("c-2", ""), ("b-1", f"{CATEGORY}/c")],
        installed=[("c-1", "")],
        binaries=[("b-1", f"{CATEGORY}/c")],
        world="",
    )
    out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--usepkg",
        "--with-bdeps=y",
        "--rebuild-if-unbuilt",
        f"{CATEGORY}/b",
    )
    assert len(rows) == 2, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/c-2" in rows[0], out
    assert rows[1].startswith("[ebuild") and f"{CATEGORY}/b-1" in rows[1], out
    assert not any(r.startswith("[binary") for r in rows), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_an_installed_parent_is_rebuilt_from_source_not_from_its_old_binary(
    emerge_binary, tmp_path, solver
):
    env = _env(
        tmp_path,
        ebuilds=[("c-1", ""), ("c-2", ""), ("b-1", f"{CATEGORY}/c")],
        installed=[("c-1", ""), ("b-1", f"{CATEGORY}/c")],
        binaries=[("b-1", f"{CATEGORY}/c")],
        world=f"{CATEGORY}/b\n",
    )
    out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--usepkg",
        "--with-bdeps=y",
        "--rebuild-if-unbuilt",
        "@world",
    )
    assert len(rows) == 2, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/c-2" in rows[0], out
    assert rows[1].startswith("[ebuild") and f"{CATEGORY}/b-1" in rows[1], out
    assert "rR" in rows[1], out
    assert not any(r.startswith("[binary") for r in rows), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_without_the_flag_the_installed_parent_keeps_its_binary(
    emerge_binary, tmp_path, solver
):
    env = _env(
        tmp_path,
        ebuilds=[("c-1", ""), ("c-2", ""), ("b-1", f"{CATEGORY}/c")],
        installed=[("c-1", ""), ("b-1", f"{CATEGORY}/c")],
        binaries=[("b-1", f"{CATEGORY}/c")],
        world=f"{CATEGORY}/b\n",
    )
    out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--usepkg",
        "--with-bdeps=y",
        "@world",
    )
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/c-2" in rows[0], out
