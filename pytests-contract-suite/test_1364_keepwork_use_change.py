"""Backlog #1364: a USE change with `FEATURES=keepwork` records the new USE and rebuilds.

After a USE change, a `FEATURES=keepwork` rebuild in the same build directory
recorded the old USE in the installed database: the kept `${T}/environment`
still carried the old `USE` and the kept `.configured`/`.compiled` stamps let
the old configuration and object stand, so the database and the image did not
describe the build. Portage 327efffc9's atlas scenario `g23_resume` (row 159,
run 2026-12-25) shows Portage's install phase re-running with the new USE and
its VDB `USE` recording `foo`; the pinned source (`lib/portage/package/ebuild/
prepare_build_dirs.py`, `prepare_build_dirs(cleanup=1)` called before each
build from `_emerge/EbuildBuild.py`, plus the `.ebuild_changed` re-source in
`bin/ebuild`) makes the phase shell start fresh rather than reuse the stale
environment. Expected value from the atlas premise and the task's rule: a
changed USE invalidates the kept phase stamps, so configure/compile/install
all rebuild with the new USE and the database records it.

Temporary roots and a generated repository. The oracle is the installed
database (`USE`, `metadata`, `environment.bz2`), the installed image and the
build-phase outputs.
"""

import bz2
import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)

NAME = "p1364"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"

BODY = """S="${WORKDIR}"
src_configure() {
	echo "configure:$(usex foo yes no)" > conf
}
src_compile() {
	echo "compile:$(usex foo yes no)" >> "${WORKDIR}/compile-ran"
	echo "compile:$(usex foo yes no)" > obj
}
src_install() {
	insinto /usr/share/${PN}
	newins conf conf
	newins obj obj
}
"""


def _write_ebuild(repo, text):
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    full = (
        'EAPI=8\nDESCRIPTION="p1364"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'IUSE="foo"\n' + text
    )
    (pkg_dir / f"{PF}.ebuild").write_text(full)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / PF).write_text(
        "DEFINED_PHASES=configure compile install\n"
        "DESCRIPTION=p1364\nEAPI=8\nIUSE=foo\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(full.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, BODY)
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text().replace('FEATURES="', 'FEATURES="keepwork ', 1))
    return root, env


def _recorded(root):
    entry = root / "var/db/pkg" / CATEGORY / PF
    use = (entry / "USE").read_text().split()
    metadata = (entry / "metadata").read_text()
    saved = bz2.decompress((entry / "environment.bz2").read_bytes()).decode()
    return use, metadata, saved


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_use_change_with_keepwork_rebuilds_with_and_records_new_use(
    emerge_binary, tmp_path, solver
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, *solver, "--oneshot", ATOM)
    assert rc == 0, out
    share = root / "usr/share" / NAME
    assert (share / "conf").read_text() == "configure:no\n", out
    assert (share / "obj").read_text() == "compile:no\n", out
    use, metadata, saved = _recorded(root)
    assert use == [], out
    assert "USE=" in metadata.splitlines(), metadata
    assert 'declare -x USE=""' in saved, saved
    builddir = tmp_path / "pt/portage" / CATEGORY / PF
    assert (builddir / ".compiled").is_file(), out
    assert (builddir / "temp/environment").is_file(), out

    use_file = tmp_path / "cfg/etc/portage/package.use"
    use_file.write_text(f"{CATEGORY}/{NAME} foo\n")
    rc, out = _emerge(emerge_binary, env, *solver, "--oneshot", ATOM)
    assert rc == 0, out

    assert (share / "conf").read_text() == "configure:yes\n", out
    assert (share / "obj").read_text() == "compile:yes\n", out
    assert (builddir / "work/compile-ran").read_text() == "compile:yes\n", out
    use, metadata, saved = _recorded(root)
    assert use == ["foo"], out
    assert "USE=foo" in metadata.splitlines(), metadata
    assert 'declare -x USE="foo"' in saved, saved


def test_unchanged_use_with_keepwork_keeps_the_stamps(emerge_binary, tmp_path):
    """Opposite: a second build with the same ebuild and USE keeps the kept
    phase stamps, so `compile` does not run again."""
    root, env = _setup(tmp_path)
    use_file = tmp_path / "cfg/etc/portage/package.use"
    use_file.write_text(f"{CATEGORY}/{NAME} foo\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    builddir = tmp_path / "pt/portage" / CATEGORY / PF
    assert (builddir / "work/compile-ran").read_text() == "compile:yes\n", out

    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    assert "'compile' has already executed for" in out, out
    assert (builddir / "work/compile-ran").read_text() == "compile:yes\n", out
    use, metadata, _ = _recorded(root)
    assert use == ["foo"], out
    assert "USE=foo" in metadata.splitlines(), metadata
