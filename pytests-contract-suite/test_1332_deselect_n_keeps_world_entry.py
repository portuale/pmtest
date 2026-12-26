"""Backlog #1332: `-C --deselect=n` keeps the world entry.

Portage 327efffc9 (the atlas's pinned tree), scenario `g18_sel` (`deselect-n`,
2026-12-24): `unmerge` (`lib/_emerge/unmerge.py`) sets
`clean_world = myopts.get("--deselect") != "n"`, so `--deselect=n` skips
`WorldSelectedPackagesSet.cleanPackage`; the package is removed but its world
entry stays. Portuale ignored the option and removed the world entry.

The opposite checks the default: without `--deselect=n` removing the atom
still drops its world entry.

Temporary roots and a generated repository. The oracle is the installed
database, the merged files and the world file.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

PKG = f"{CATEGORY}/p1332"


def _ebuild(repo, name="p1332", version="1"):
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
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _install_world_pkg(tmp_path, emerge_binary):
    root, env = _scenario(tmp_path)
    _ebuild(tmp_path / "repo")
    write_repo_categories(tmp_path / "repo")
    rc, out = _emerge(emerge_binary, env, f"={PKG}-1")
    assert rc == 0, out
    assert PKG in (root / "var/lib/portage/world").read_text().split(), out
    return root, env


def test_deselect_n_keeps_the_world_entry(tmp_path, emerge_binary):
    root, env = _install_world_pkg(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "-C", PKG, "--deselect=n")
    assert rc == 0, out
    assert not _installed(root, "p1332-1"), out
    assert not (root / "usr/share/p1332/v").exists(), out
    assert (root / "var/lib/portage/world").read_text().split() == [PKG], out


def test_default_unmerge_still_removes_the_world_entry(tmp_path, emerge_binary):
    """Opposite: without `--deselect=n` the world entry is dropped."""
    root, env = _install_world_pkg(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "-C", PKG)
    assert rc == 0, out
    assert not _installed(root, "p1332-1"), out
    assert not (root / "usr/share/p1332/v").exists(), out
    assert PKG not in (root / "var/lib/portage/world").read_text().split(), out
