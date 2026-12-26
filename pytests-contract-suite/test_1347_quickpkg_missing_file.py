"""Backlog #1347: `quickpkg` packs a package with an installed file missing.

Expected behaviour, from real Portage 327efffc9 (`bin/quickpkg` ->
`lib/portage/gpkg.py` `gpkg._quickpkg` and `lib/portage/dbapi/vartree.py`
`tar_contents`): a CONTENTS entry whose installed file is gone is reported
as `Missing file from local system: "<path>"` and skipped; the files still
present are packed and the command exits 0. Observed in the
`../portage-atlas` scenario `g20_quickpkg` run 11 against Portage
327efffc9, 2026-12-24.

Temporary root and generated repository; the PM runs as root through
`sudo -n`. The oracle is the exit status, the message words and the archive
members.
"""

import subprocess

from quickpkg_staging_support import (
    CATEGORY,
    cleanup,
    collect_sestante_pkgdir,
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


NAME = "p1347"
BODY = body(NAME)


def _setup(tmp_path):
    sc = setup(tmp_path, NAME, BODY)
    ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
    return sc


def test_quickpkg_skips_a_missing_file_and_succeeds(tmp_path, emerge_binary):
    sc = _setup(tmp_path)
    try:
        gone = sc.root / f"usr/share/{NAME}/gone"
        subprocess.run([*sc.sudo, "rm", "-f", str(gone)], check=True)
        out = ok(sc, [sc.sestante, "quickpkg", sc.atom])
        assert "Missing file from local system" in out, out
        assert "gone" in out, out
        assert f" - {sc.atom}-1:" in out, out
        collect_sestante_pkgdir(sc)
        archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
        assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))
        members = set(read_archive(archive))
        assert any(m.endswith(f"usr/share/{NAME}/kept") for m in members), members
        assert not any(m.endswith(f"usr/share/{NAME}/gone") for m in members), members
    finally:
        cleanup(sc)


def test_quickpkg_with_all_files_present_packs_them(tmp_path, emerge_binary):
    """Opposite: a complete package has no missing-file report and both paths."""
    sc = _setup(tmp_path)
    try:
        out = ok(sc, [sc.sestante, "quickpkg", sc.atom])
        assert "Missing file from local system" not in out, out
        collect_sestante_pkgdir(sc)
        archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
        assert archive.is_file(), out
        members = set(read_archive(archive))
        assert any(m.endswith(f"usr/share/{NAME}/kept") for m in members), members
        assert any(m.endswith(f"usr/share/{NAME}/gone") for m in members), members
    finally:
        cleanup(sc)
