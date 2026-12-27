"""The world file keeps the slot the user named when no ebuild has it any more.

Ground: charter, a healthy installation: `--depclean` must not remove what the
user asked for. `emerge -K cat/pkg:old` asks for that slot. When the ebuild of
the slot has left the repository, only the installed database knows the slot,
and a bare `cat/pkg` in the world file is satisfied by any other slot. Portage
327efffc9 `lib/_emerge/create_world_atom.py` looks at the installed packages
for the same reason ("SLOT comes from an installed package and there is no
matching SLOT in the ebuild repository").

Temporary roots and a generated repository. The oracle is the world file.
"""

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario
from test_1362_download_never_overwrites_local import hashlib

PKG = f"{CATEGORY}/worldslot"


def _ebuild(repo, version, slot):
    pf = f"worldslot-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        'src_install() {\n\tdodir /usr/share/${PF}\n\techo x > "${ED}"/usr/share/${PF}/x || die\n}\n'
    )
    for path, body in (
        (repo / CATEGORY / "worldslot" / f"{pf}.ebuild", text),
        (
            repo / "metadata/md5-cache" / CATEGORY / pf,
            f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
            f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n",
        ),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


@pytest.mark.parametrize("others", [("2", "2"), ("2", "0"), None])
def test_the_slot_of_a_binary_without_ebuild_is_recorded(emerge_binary, tmp_path, others):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "1", "old")
    if others:
        _ebuild(repo, *others)
    write_repo_categories(repo)
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    rc, out = _emerge(emerge_binary, env, "-B", f"={PKG}-1")
    assert rc == 0, out
    (repo / CATEGORY / "worldslot/worldslot-1.ebuild").unlink()
    (repo / "metadata/md5-cache" / CATEGORY / "worldslot-1").unlink()

    rc, out = _emerge(emerge_binary, env, "-K", f"{PKG}:old")
    assert rc == 0, out
    assert _installed(root, "worldslot-1"), out
    world = (root / "var/lib/portage/world").read_text().split()
    assert world == [f"{PKG}:old"], out
