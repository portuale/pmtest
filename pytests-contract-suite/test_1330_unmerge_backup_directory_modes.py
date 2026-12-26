"""Backlog #1330: `unmerge-backup` packages keep directory modes.

`FEATURES=unmerge-backup` calls the same `quickpkg_from_vdb` staging as
`quickpkg` (Portage `dblink._pre_unmerge_backup` -> `_quickpkg_dblink` ->
`bin/quickpkg`). Portage 327efffc9's `tar_contents`
(`lib/portage/dbapi/vartree.py:6614-6620`) reads each directory's mode from
the live tree, so a 0750 or 1777 directory comes back with that mode when
the backup package is merged. Portuale's `stage_contents_for_quickpkg`
created every directory with `create_dir_all`, so the backup's directories
took the merge process umask (0755) instead of 0750/1777. Observed in the
`../portage-atlas` scenario `g20_dirmodes` against Portage 327efffc9,
2026-12-24.

Temporary root and generated repository; the PM runs as root through
`sudo -n`. The oracle is the on-disk directory modes after merging the
backup package created by `emerge --unmerge`.
"""

import os

from quickpkg_staging_support import (
    CATEGORY,
    cleanup,
    inspect,
    ok,
    setup,
)
from test_1329_quickpkg_directory_modes import (
    assert_modes,
    body,
    expected_modes,
)

NAME = "p1330"
EXPECTED_MODES = expected_modes(NAME)


def _setup_with_backup(tmp_path):
    sc = setup(
        tmp_path,
        NAME,
        body(NAME),
        make_conf_extra='FEATURES="${FEATURES} unmerge-backup"\n',
    )
    ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
    return sc


def test_unmerge_backup_keeps_directory_modes(emerge_binary, tmp_path):
    sc = _setup_with_backup(tmp_path)
    try:
        assert_modes(sc, EXPECTED_MODES, "after source merge")

        out = ok(sc, [sc.emerge, "--unmerge", sc.atom])
        assert f">>> Building backup package for {sc.atom}-1" in out, out
        assert ">>> Wrote " in out, out
        archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
        assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))
        assert not (sc.root / "usr/share/p1330").exists()

        out = ok(sc, [sc.emerge, "--usepkgonly", f"={sc.atom}-1"])
        assert ">>> Emerging binary" in out, out
        assert_modes(sc, EXPECTED_MODES, "after unmerge-backup + binary merge")
    finally:
        cleanup(sc)


def test_an_existing_directory_keeps_its_own_mode(emerge_binary, tmp_path):
    """Opposite: a directory already present in the target root is never
    chmodded by the merge (Portage `mergeme`), so its own mode survives."""
    sc = _setup_with_backup(tmp_path)
    try:
        ok(sc, [sc.emerge, "--unmerge", sc.atom])
        existing = sc.root / "var/lib/p1330"
        existing.mkdir(parents=True)
        os.chmod(existing, 0o755)

        ok(sc, [sc.emerge, "--usepkgonly", f"={sc.atom}-1"])
        assert inspect(sc, existing)["mode"] == 0o755
    finally:
        cleanup(sc)
