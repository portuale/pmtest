"""Backlog #1354: a removal that keeps a library prints its `>>> needed` lines.

Portage 327efffc9 (the atlas's pinned tree), `dblink._prune_plib_registry`
(`lib/portage/dbapi/vartree.py`): during an unmerge that preserves a
still-linked library it prints `>>> needed   <obj|sym> <path>` for every
preserved path, with the path under `ROOT` as `dblink.getcontents()` keys
it. The atlas scenario `g19_plib unmerge` (2026-12-24) recorded the two
lines from Portage while portuale kept the library silently.

The opposite keeps a removal that preserves nothing silent.

Temporary roots and a generated repository. The oracle is the exit
status, the message words, the live files and the installed database.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

LIB = f"{CATEGORY}/p1354lib"


def _write_ebuild(repo, name, version, body, rdepend=""):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
        'S="${WORKDIR}"\n'
        f"{body}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=compile install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _make_env(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(
        repo,
        "p1354lib",
        "1",
        """src_compile() {
  echo 'int p1354(void){return 1;}' > l.c
  gcc -shared -fPIC -Wl,-soname,libp1354.so.1 -o libp1354.so.1.0.0 l.c || die
}
src_install() {
  insinto /usr/lib
  insopts -m0755
  doins libp1354.so.1.0.0
  dosym libp1354.so.1.0.0 /usr/lib/libp1354.so.1
}""",
    )
    _write_ebuild(
        repo,
        "p1354use",
        "1",
        """src_compile() {
  echo 'int p1354(void){return 0;}' > l.c
  gcc -shared -fPIC -Wl,-soname,libp1354.so.1 -o libp1354.so.1 l.c || die
  echo 'int p1354(void); int main(void){return p1354();}' > m.c
  gcc -o use m.c ./libp1354.so.1 || die
}
src_install() {
  insinto /usr/bin
  insopts -m0755
  doins use
}""",
        rdepend="dev-libs/p1354lib",
    )
    write_repo_categories(repo)
    return root, env


def test_unmerge_prints_needed_lines_for_a_preserved_library(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={LIB}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", "=dev-libs/p1354use-1")
    assert rc == 0, out

    rc, out = _emerge(emerge_binary, env, "--unmerge", LIB)
    assert rc == 0, out
    assert f">>> needed   sym {root}/usr/lib/libp1354.so.1" in out, out
    assert f">>> needed   obj {root}/usr/lib/libp1354.so.1.0.0" in out, out
    assert (root / "usr/lib/libp1354.so.1").is_symlink(), out
    assert (root / "usr/lib/libp1354.so.1.0.0").is_file(), out
    assert not _installed(root, "p1354lib-1"), out


def test_unmerge_without_a_consumer_prints_no_needed_line(tmp_path, emerge_binary):
    """Opposite: a removal that keeps no library prints no `>>> needed`."""
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={LIB}-1")
    assert rc == 0, out

    rc, out = _emerge(emerge_binary, env, "--unmerge", LIB)
    assert rc == 0, out
    assert ">>> needed" not in out, out
    assert not (root / "usr/lib/libp1354.so.1.0.0").exists(), out
    assert not _installed(root, "p1354lib-1"), out
