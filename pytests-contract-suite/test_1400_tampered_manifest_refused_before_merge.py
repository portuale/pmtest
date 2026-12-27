"""Backlog #1400: a tampered thick Manifest is refused before the first merge.

Portage 327efffc9 checks the ebuild manifests before merging anything
(`_emerge/Scheduler.py::_check_manifests`, and the resolution-time masking
shown by atlas fixture `g26_pretend` run 2, 2026-12-25). Portuale verified a
package's tree only when its own build started, so the first package merged
and entered world before the tampered one failed.

Temporary roots and a generated thick repository. The oracle is the exit
status, the installed database, the merged files and the output.
"""

import hashlib
import os

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

A = "t1400a"
M = "t1400m"


def _write_cache(repo, pf, text, name):
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _write_pkg(repo, name, version="1"):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    ebuild = pkg_dir / f"{pf}.ebuild"
    ebuild.write_text(text)
    _write_cache(repo, pf, text, name)
    return pkg_dir, ebuild


def _write_manifest(pkg_dir, ebuild_name):
    data = (pkg_dir / ebuild_name).read_bytes()
    line = (
        f"EBUILD {ebuild_name} {len(data)} "
        f"BLAKE2B {hashlib.blake2b(data).hexdigest()} "
        f"SHA512 {hashlib.sha512(data).hexdigest()}\n"
    )
    (pkg_dir / "Manifest").write_text(line)


def _tamper(repo, name, version="1"):
    pf = f"{name}-{version}"
    ebuild = repo / CATEGORY / name / f"{pf}.ebuild"
    text = ebuild.read_text() + "# tampered after the Manifest was written\n"
    ebuild.write_text(text)
    _write_cache(repo, pf, text, name)


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    (repo / "metadata/layout.conf").write_text("masters =\n")
    a_dir, a_ebuild = _write_pkg(repo, A)
    m_dir, m_ebuild = _write_pkg(repo, M)
    _write_manifest(a_dir, a_ebuild.name)
    _write_manifest(m_dir, m_ebuild.name)
    return root, env, repo


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"])
def test_a_tampered_manifest_stops_before_the_first_merge(emerge_binary, tmp_path, solver):
    root, env, repo = _setup(tmp_path)
    _tamper(repo, M)
    rc, out = _emerge(
        emerge_binary, env, "--color=n", *solver, f"{CATEGORY}/{A}", f"{CATEGORY}/{M}"
    )
    assert rc == 1, out
    assert not _installed(root, f"{A}-1"), out
    assert not _installed(root, f"{M}-1"), out
    assert not (root / f"usr/share/{A}/v").exists(), out
    world = root / "var/lib/portage/world"
    assert A not in world.read_text(), out
    assert f"{M}-1.ebuild" in out, out
    assert "Manifest" in out, out
    assert "differs" in out or "size" in out, out


def test_a_matching_thick_manifest_still_merges_both_packages(emerge_binary, tmp_path):
    """Opposite: the same thick tree with a matching Manifest merges both."""
    root, env, _ = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n", f"{CATEGORY}/{A}", f"{CATEGORY}/{M}"
    )
    assert rc == 0, out
    assert _installed(root, f"{A}-1"), out
    assert _installed(root, f"{M}-1"), out
    assert (root / f"usr/share/{A}/v").exists(), out
    assert (root / f"usr/share/{M}/v").exists(), out
