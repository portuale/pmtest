"""Backlog #1331: `-C @myset` removes the set from `world_sets`.

Portage 327efffc9 (the atlas's pinned tree), scenario `g18_sel` (`unmerge-set`,
2026-12-24): `unmerge` (`lib/_emerge/unmerge.py`) removes every set argument
from `world_sets` after the removal loop (`sets["selected"].remove("@name")`
for `root_config.setconfig.active`). Portuale removed the set's members and
left `@mine` in `world_sets`, so the next world update selected the set again.

The opposite keeps an unrelated set: removing an atom leaves the sets that
were not passed as targets in `world_sets`.

Temporary roots and a generated repository. The oracle is the installed
database, the merged files and the world files.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

PKGA = f"{CATEGORY}/p1331a"
PKGB = f"{CATEGORY}/p1331b"


def _ebuild(repo, name, version="1"):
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


def test_unmerge_of_a_set_drops_the_set_from_world_sets(tmp_path, emerge_binary):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1331a")
    _ebuild(repo, "p1331b")
    write_repo_categories(repo)
    sets_dir = tmp_path / "cfg/etc/portage/sets"
    sets_dir.mkdir(parents=True, exist_ok=True)
    (sets_dir / "mine").write_text(f"{PKGA}\n")
    (sets_dir / "other").write_text(f"{PKGB}\n")
    rc, out = _emerge(
        emerge_binary, env, "--oneshot", f"={PKGA}-1", f"={PKGB}-1"
    )
    assert rc == 0, out
    (root / "var/lib/portage/world_sets").write_text("@mine\n@other\n")

    rc, out = _emerge(emerge_binary, env, "-C", "@mine")
    assert rc == 0, out
    assert not _installed(root, "p1331a-1"), out
    assert not (root / "usr/share/p1331a/v").exists(), out
    assert _installed(root, "p1331b-1"), out
    assert (root / "usr/share/p1331b/v").is_file(), out
    assert (root / "var/lib/portage/world_sets").read_text() == "@other\n", out


def test_removing_an_atom_keeps_unrelated_world_sets(tmp_path, emerge_binary):
    """Opposite: an explicit atom does not remove a set it is not targeting."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1331a")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKGA}-1")
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{PKGA}\n")
    (root / "var/lib/portage/world_sets").write_text("@mine\n")

    rc, out = _emerge(emerge_binary, env, "-C", PKGA)
    assert rc == 0, out
    assert not _installed(root, "p1331a-1"), out
    assert not (root / "usr/share/p1331a/v").exists(), out
    assert (root / "var/lib/portage/world").read_text() == "", out
    assert (root / "var/lib/portage/world_sets").read_text() == "@mine\n", out
