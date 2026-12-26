"""Backlog #1329: `quickpkg` stores directories with their installed modes.

Expected behaviour, from Portage 327efffc9 (`tar_contents`,
`lib/portage/dbapi/vartree.py:6614-6620`): each CONTENTS entry's mode, uid,
gid and mtime are read from the live installed tree, so a package that
installs a 0750 and a 1777 directory keeps those modes in the archive and
after merging it. Portuale's `stage_contents_for_quickpkg` created every
directory with `create_dir_all`, so under `quickpkg`'s default umask 0077
(`bin/quickpkg`) every directory in the package was 0700 and merging it gave
`/usr` mode 0700. Observed in the `../portage-atlas` scenario `g20_dirmodes`
against Portage 327efffc9, 2026-12-24.

Temporary root and generated repository; the PM runs as root through
`sudo -n`. The oracle is the on-disk directory modes after merging the
quickpkg package.
"""

import os

from quickpkg_staging_support import (
    CATEGORY,
    cleanup,
    collect_sestante_pkgdir,
    inspect,
    ok,
    setup,
)

def body(name):
    return (
        f"\tinsinto /usr/share/{name}\n"
        "\techo data > data || die\n"
        "\tdoins data || die\n"
        f"\tkeepdir /var/lib/{name} /var/spool/{name} || die\n"
        f"\tfperms 0750 /var/lib/{name} || die\n"
        f"\tfperms 1777 /var/spool/{name} || die"
    )


def expected_modes(name):
    return {
        "/usr": 0o755,
        "/usr/share": 0o755,
        f"/usr/share/{name}": 0o755,
        f"/var/lib/{name}": 0o750,
        "/var/spool": 0o755,
        f"/var/spool/{name}": 0o1777,
    }


NAME = "p1329"
BODY = body(NAME)
EXPECTED_MODES = expected_modes(NAME)


def assert_modes(sc, expected, where):
    for rel, want in expected.items():
        got = inspect(sc, sc.root / rel.lstrip("/"))["mode"]
        assert got == want, f"{where}: {rel} mode {oct(got)} != {oct(want)}"


def test_quickpkg_keeps_directory_modes(emerge_binary, tmp_path):
    sc = setup(tmp_path, NAME, BODY)
    try:
        ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
        assert_modes(sc, EXPECTED_MODES, "after source merge")

        out = ok(sc, [sc.sestante, "quickpkg", sc.atom])
        assert f" - {sc.atom}-1:" in out, out
        assert "Packages can be found in" in out, out
        collect_sestante_pkgdir(sc)
        archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
        assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))

        ok(sc, [sc.emerge, "--unmerge", sc.atom])
        assert not (sc.root / "usr/share/p1329").exists()

        out = ok(sc, [sc.emerge, "--usepkgonly", f"={sc.atom}-1"])
        assert ">>> Emerging binary" in out, out
        assert ">>> Completed" in out, out
        assert_modes(sc, EXPECTED_MODES, "after quickpkg + binary merge")
        assert (sc.root / "usr/share/p1329/data").read_text() == "data\n"
    finally:
        cleanup(sc)


def test_an_existing_directory_keeps_its_own_mode(emerge_binary, tmp_path):
    """Opposite: a directory already present in the target root is never
    chmodded by the merge (Portage `mergeme`), so its own mode survives."""
    sc = setup(tmp_path, NAME, BODY)
    try:
        ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
        ok(sc, [sc.sestante, "quickpkg", sc.atom])
        collect_sestante_pkgdir(sc)
        ok(sc, [sc.emerge, "--unmerge", sc.atom])

        existing = sc.root / "usr/share/p1329"
        existing.mkdir(parents=True)
        os.chmod(existing, 0o755)
        keep = sc.root / "usr/share/keep"
        keep.write_text("x\n")

        ok(sc, [sc.emerge, "--usepkgonly", f"={sc.atom}-1"])
        assert inspect(sc, existing)["mode"] == 0o755
        assert (existing / "data").read_text() == "data\n"
        assert keep.read_text() == "x\n"
    finally:
        cleanup(sc)
