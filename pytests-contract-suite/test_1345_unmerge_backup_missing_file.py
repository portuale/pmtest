"""Backlog #1345: `unmerge-backup` skips an installed file that is gone.

Expected behaviour, from real Portage 327efffc9 (`lib/portage/gpkg.py`
`gpkg._quickpkg`, `lib/portage/dbapi/vartree.py` `tar_contents`): a
CONTENTS entry whose installed path is missing is reported as
`Missing file from local system: "<path>"` and skipped, the rest of the
package is still packed, and the removal proceeds. Portuale failed the
whole backup quickpkg on the missing file, so `FEATURES=unmerge-backup`
blocked `emerge -C`. Observed in the `../portage-atlas` scenario
`g18_backup` against Portage 327efffc9, 2026-12-24.

Temporary root and generated repository; the PM runs as root through
`sudo -n`. The oracle is the exit status, the message words, the removed
files and VDB entry, and the backup archive contents.
"""

import subprocess

from quickpkg_staging_support import (
    CATEGORY,
    archive_path,
    cleanup,
    ok,
    read_archive,
    setup,
)


def body(name):
    return (
        f"\tinsinto /usr/share/{name}\n"
        "\techo keep > kept; doins kept || die\n"
        "\techo gone > gone; doins gone || die"
    )


NAME = "p1345"
BODY = body(NAME)


def _setup(tmp_path):
    sc = setup(
        tmp_path,
        NAME,
        BODY,
        make_conf_extra='FEATURES="${FEATURES} unmerge-backup"\n',
    )
    ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
    return sc


def _members(archive):
    return set(read_archive(archive))


def test_unmerge_backup_skips_a_missing_file_and_removes(tmp_path, emerge_binary):
    sc = _setup(tmp_path)
    try:
        gone = sc.root / f"usr/share/{NAME}/gone"
        subprocess.run([*sc.sudo, "rm", "-f", str(gone)], check=True)
        out = ok(sc, [sc.emerge, "--unmerge", sc.atom])
        assert "Missing file from local system" in out, out
        assert "gone" in out, out
        assert f">>> Building backup package for {sc.atom}-1" in out, out
        assert not (sc.root / "var/db/pkg" / CATEGORY / sc.pf).exists(), out
        assert not (sc.root / f"usr/share/{NAME}/kept").exists(), out
        archive = archive_path(sc)
        assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))
        members = _members(archive)
        assert any(m.endswith(f"usr/share/{NAME}/kept") for m in members), members
        assert not any(m.endswith(f"usr/share/{NAME}/gone") for m in members), members
    finally:
        cleanup(sc)


def test_unmerge_backup_with_all_files_present_keeps_them(tmp_path, emerge_binary):
    """Opposite: no missing file, no missing-file report and both paths kept."""
    sc = _setup(tmp_path)
    try:
        out = ok(sc, [sc.emerge, "--unmerge", sc.atom])
        assert "Missing file from local system" not in out, out
        archive = archive_path(sc)
        assert archive.is_file(), out
        members = _members(archive)
        assert any(m.endswith(f"usr/share/{NAME}/kept") for m in members), members
        assert any(m.endswith(f"usr/share/{NAME}/gone") for m in members), members
        assert not (sc.root / "var/db/pkg" / CATEGORY / sc.pf).exists(), out
    finally:
        cleanup(sc)
