"""Backlog #1397: a version-pinned request records the slot in world.

Portage 327efffc9 (the atlas's pinned tree), `create_world_atom`
(`lib/_emerge/create_world_atom.py`): "If the argument atom is precise enough
to identify a specific slot then a slot atom will be returned." A package with
several SLOTs (or a lone non-`"0"` SLOT) is slotted, and a `=cpv` argument that
matches candidates in exactly one slot records `cat/pkg:slot`. Requesting two
slots of one package must therefore record BOTH slot atoms in world, so the
next `--depclean` keeps the slots the user asked for (charter property: the
world set names what the user selected). The atlas scenario `g25_worldslot`
(run 2026-12-25) shows Portage recording `dev-libs/c:0` and `dev-libs/c:2`
while Portuale recorded the bare name.

A single-slot package (one `"0"` slot) is not slotted and keeps the bare name
even when the request pins a version.

Temporary roots and a generated repository. The oracle is the world file and
its `>>> Recording ...` status lines.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

PKG = f"{CATEGORY}/p1397c"
SINGLE = f"{CATEGORY}/p1397s"


def _ebuild(repo, name, version, slot="0"):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _two_slot_repo(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1397c", "1", slot="0")
    _ebuild(repo, "p1397c", "2", slot="2")
    write_repo_categories(repo)
    return root, env, repo


def test_two_versioned_requests_record_both_slots(tmp_path, emerge_binary):
    root, env, _repo = _two_slot_repo(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--color=n", f"={PKG}-1", f"={PKG}-2")
    assert rc == 0, out
    assert f'>>> Recording {PKG}:0 in "world" favorites file...' in out, out
    assert f'>>> Recording {PKG}:2 in "world" favorites file...' in out, out
    assert (root / "var/lib/portage/world").read_text() == f"{PKG}:0\n{PKG}:2\n", out


def test_two_versioned_requests_one_at_a_time_record_both_slots(tmp_path, emerge_binary):
    root, env, _repo = _two_slot_repo(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--color=n", f"={PKG}-1")
    assert rc == 0, out
    assert (root / "var/lib/portage/world").read_text() == f"{PKG}:0\n", out
    rc, out = _emerge(emerge_binary, env, "--color=n", f"={PKG}-2")
    assert rc == 0, out
    assert f'>>> Recording {PKG}:2 in "world" favorites file...' in out, out
    assert (root / "var/lib/portage/world").read_text() == f"{PKG}:0\n{PKG}:2\n", out


def test_single_slot_package_keeps_its_bare_name(tmp_path, emerge_binary):
    """Opposite: a lone ``0`` SLOT is not slotted, so a pinned request stays bare."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1397s", "1", slot="0")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--color=n", f"={SINGLE}-1")
    assert rc == 0, out
    assert f'>>> Recording {SINGLE} in "world" favorites file...' in out, out
    assert (root / "var/lib/portage/world").read_text() == f"{SINGLE}\n", out
