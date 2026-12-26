"""Backlog #1321: `/bin -> usr/bin` hides a cross-package file collision.

With `/bin` symlinked to `usr/bin`, `a-1` installing `/bin/x` and `b-1`
installing `/usr/bin/x` write one live file. Portuale matched `CONTENTS`
literally, so `b-1` overwrote `a-1`'s file with no collision report, and
removing `a` afterwards deleted the file `b` relied on. Expected behaviour:

- Refusal of `b-1` and naming `a-1` as the owner: Portage 327efffc9 (the
  atlas's pinned tree) `lib/portage/dbapi/vartree.py` `_collision_protect`
  (`_owners.get_owners` under `protect-owned`, abort at `vartree.py:4974-4992`
  with "Package ... NOT merged due to file collisions"), where
  `_owners_db.iter_owners` matches recorded parent directories by live inode
  (`_dir_aliases`, `vartree.py:1649-1667`, `:1740-1745`). The atlas scenario
  `g17_misc` (`usrmove2`, 2026-12-24 run here) recorded Portage rc 1 on `b-1`,
  `/usr/bin/x` still holding `a\\n`, and `a-1` still the sole installed owner.
- Removal never deleting a file another installed package owns: charter
  healthy-installation goal and charter property 4 (removal must not break
  other packages). Even when the user explicitly sets `-protect-owned` so `b-1`
  may land (Portage's "merged despite file collisions" arm, `vartree.py:4981-4984`),
  `b`'s `CONTENTS` claims `/usr/bin/x`, so removing `a` must leave it in place.
  Portage's `_unmerge_pkgfiles` checks only `others_in_slot`
  (`vartree.py:3023-3026`); copying that cross-package blind spot would delete a
  surviving package's file, which the charter forbids copying.
- Opposite (same-package upgrade is no collision): `usrmove` in `g17_misc`
  (`a-1` at `/bin/x`, `a-2` at `/usr/bin/x`) merges rc 0 on Portage
  (`vartree.py:4130-4133` excludes `mypkglist` members via `isowner` ->
  `_match_contents` parent-inode match, `vartree.py:3531-3569`), even with
  `collision-protect` on.

Temporary roots and a generated repository. The oracle is the exit status,
the message words, the live file contents and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG_A = f"{CATEGORY}/p1321a"
PKG_B = f"{CATEGORY}/p1321b"

BODY_A_BIN = 'dodir /bin\necho a > "${ED}/bin/x"'
BODY_B_USR = 'dodir /usr/bin\necho b > "${ED}/usr/bin/x"'
BODY_A2_USR = 'dodir /usr/bin\necho 2 > "${ED}/usr/bin/x"'


def _write_ebuild(repo, name, version, body):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        f"src_install() {{\n{body}\n}}\n"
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


def _make_env(tmp_path, ebuilds, features=""):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name, version, body in ebuilds:
        _write_ebuild(repo, name, version, body)
    write_repo_categories(repo)
    if features:
        conf = tmp_path / "cfg/etc/portage/make.conf"
        conf.write_text(conf.read_text() + f'\nFEATURES="${{FEATURES}} {features}"\n')
    (root / "usr/bin").mkdir(parents=True, exist_ok=True)
    (root / "bin").symlink_to("usr/bin")
    return root, env


def test_other_package_collision_through_bin_is_refused(emerge_binary, tmp_path):
    root, env = _make_env(
        tmp_path,
        [("p1321a", "1", BODY_A_BIN), ("p1321b", "1", BODY_B_USR)],
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG_A}-1")
    assert rc == 0, out
    assert (root / "usr/bin/x").read_text() == "a\n", out

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG_B}-1")
    assert rc == 1, out
    assert "NOT merged due to file collisions" in out, out
    assert "file collisions" in out, out
    assert "dev-libs/p1321a-1" in out, out
    assert "/usr/bin/x" in out, out
    assert not _installed(root, "p1321b-1"), out
    assert (root / "usr/bin/x").read_text() == "a\n", out

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG_A)
    assert rc == 0, out
    assert not _installed(root, "p1321a-1"), out
    assert not (root / "usr/bin/x").exists(), out


def test_removing_a_never_deletes_file_owned_by_b(emerge_binary, tmp_path):
    """Even with `-protect-owned` letting both records coexist, `b`'s file stays."""
    root, env = _make_env(
        tmp_path,
        [("p1321a", "1", BODY_A_BIN), ("p1321b", "1", BODY_B_USR)],
        features="-protect-owned",
    )
    for pkg in (PKG_A, PKG_B):
        rc, out = _emerge(emerge_binary, env, "--oneshot", f"={pkg}-1")
        assert rc == 0, out
        assert _installed(root, f"{pkg.rsplit('/', 1)[1]}-1"), out
    assert (root / "usr/bin/x").read_text() == "b\n", out

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG_A)
    assert rc == 0, out
    assert not _installed(root, "p1321a-1"), out
    assert _installed(root, "p1321b-1"), out
    assert (root / "usr/bin/x").is_file(), out
    assert (root / "usr/bin/x").read_text() == "b\n", out

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG_B)
    assert rc == 0, out
    assert not _installed(root, "p1321b-1"), out
    assert not (root / "usr/bin/x").exists(), out


@pytest.mark.parametrize("features", ["", "collision-protect"])
def test_same_package_upgrade_through_bin_is_no_collision(emerge_binary, tmp_path, features):
    """Opposite: `a-1` at `/bin/x` upgraded by `a-2` at `/usr/bin/x` merges cleanly."""
    root, env = _make_env(
        tmp_path,
        [("p1321a", "1", BODY_A_BIN), ("p1321a", "2", BODY_A2_USR)],
        features=features,
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG_A}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG_A}-2")
    assert rc == 0, out
    assert "file collisions" not in out, out
    assert "NOT merged" not in out, out
    assert not _installed(root, "p1321a-1"), out
    assert _installed(root, "p1321a-2"), out
    assert (root / "usr/bin/x").read_text() == "2\n", out
