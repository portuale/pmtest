"""Backlog #1340: `-C 'cat/*'` removes the matching installed packages.

Portage 327efffc9 (the atlas's pinned tree), scenario `g18_sel`
(`wildcard-and-bare`, 2026-12-24): `action_uninstall`
(`lib/_emerge/actions.py`) accepts a target containing `*` as an
`Atom(..., allow_repo=True, allow_wildcard=True)`, expands it over
`vardb.cpv_all()` with `match_from_list`, and removes the matching installed
packages. Portuale parsed `dev-libs/*` as a strict atom and failed with
`invalid atom`.

The opposite keeps explicit-atom removal unchanged: `-C dev-libs/pkg` removes
only that package.

Temporary roots and a generated repository. The oracle is the installed
database, the merged files and the exit status.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

PKGA = f"{CATEGORY}/p1340a"
PKGB = f"{CATEGORY}/p1340b"
PKGC = "app-misc/p1340c"


def _ebuild(repo, name, version="1"):
    category, package = name.split("/")
    pf = f"{package}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n'
        "}\n"
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / category
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _install_all(tmp_path, emerge_binary):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name in (PKGA, PKGB, PKGC):
        _ebuild(repo, name)
    write_repo_categories(repo)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--oneshot",
        f"={PKGA}-1",
        f"={PKGB}-1",
        f"={PKGC}-1",
    )
    assert rc == 0, out
    return root, env


def test_unmerge_wildcard_removes_matching_installed_packages(
    tmp_path, emerge_binary
):
    root, env = _install_all(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "-C", f"{CATEGORY}/*")
    assert rc == 0, out
    assert "invalid atom" not in out, out
    assert not _installed(root, "p1340a-1"), out
    assert not _installed(root, "p1340b-1"), out
    assert not (root / "usr/share/p1340a/v").exists(), out
    assert not (root / "usr/share/p1340b/v").exists(), out
    assert (root / "var/db/pkg/app-misc/p1340c-1").is_dir(), out
    assert (root / "usr/share/p1340c/v").is_file(), out


def test_unmerge_of_an_explicit_atom_still_targets_only_that_package(
    tmp_path, emerge_binary
):
    """Opposite: an explicit atom removes only its own package."""
    root, env = _install_all(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "-C", PKGA)
    assert rc == 0, out
    assert not _installed(root, "p1340a-1"), out
    assert not (root / "usr/share/p1340a/v").exists(), out
    assert _installed(root, "p1340b-1"), out
    assert (root / "var/db/pkg/app-misc/p1340c-1").is_dir(), out
