"""Backlog #1153: `quickpkg` staging keeps file ownership, mtime and xattrs.

`stage_contents_for_quickpkg` used `std::fs::copy` for every installed file,
which copies content and mode but never the owner, mtime or extended
attributes. Portage 327efffc9's `tar_contents`
(`lib/portage/dbapi/vartree.py:6614-6620, 6667-6678`) takes uid, gid and
mtime from the live file with `os.lstat` and stores every xattr in a
`SCHILY.xattr.*` pax header when `FEATURES=xattr`. So a `quickpkg` package
records the installed owner, mtime and xattrs (xpak + `FEATURES=xattr`; gpkg
never stores xattrs) and merging it back restores them. Observed in the
`../portage-atlas` scenario `g20_dirmodes` (Portage 327efffc9, 2026-12-24)
for the archive side, and here directly for file metadata.

Temporary root and generated repository; the PM runs as root through
`sudo -n`, because the test chowns installed files to uid/gid 1:1. The oracle
is the binpkg archive's member metadata and the merged tree.
"""

import pytest

from quickpkg_staging_support import (
    CATEGORY,
    archive_path,
    chown_chmod_mtime_xattr,
    chown_mtime_symlink,
    cleanup,
    collect_sestante_pkgdir,
    inspect,
    make_pkgdir_readable,
    ok,
    read_archive,
    read_text,
    setup,
)

NAME = "p1153"
BODY = (
    "\tdodir /usr/share/p1153\n"
    '\techo payload > "${ED}"/usr/share/p1153/data || die\n'
    "\tln -s data \"${ED}\"/usr/share/p1153/link || die\n"
    "\tkeepdir /var/lib/p1153 || die\n"
    "\tfperms 0750 /var/lib/p1153 || die"
)
FILE_MTIME = 1600000000
LINK_MTIME = 1600000002
DIR_MTIME = 1600000001


@pytest.mark.parametrize("binpkg_format", ["gpkg", "xpak"])
def test_quickpkg_keeps_installed_metadata(emerge_binary, tmp_path, binpkg_format):
    sc = setup(
        tmp_path,
        NAME,
        BODY,
        make_conf_extra=(
            f'BINPKG_FORMAT="{binpkg_format}"\n'
            'FEATURES="${FEATURES} xattr"\n'
        ),
    )
    try:
        ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
        data = sc.root / "usr/share/p1153/data"
        link = sc.root / "usr/share/p1153/link"
        keepdir = sc.root / "var/lib/p1153"
        chown_chmod_mtime_xattr(
            sc, data, 1, 1, 0o640, FILE_MTIME, {"user.portuale_test": "kept"}
        )
        chown_mtime_symlink(sc, link, 1, 1, LINK_MTIME)
        chown_chmod_mtime_xattr(sc, keepdir, 1, 1, 0o750, DIR_MTIME)

        out = ok(sc, [sc.sestante, "quickpkg", sc.atom])
        assert f" - {sc.atom}-1:" in out, out
        collect_sestante_pkgdir(sc)
        archive = archive_path(sc, binpkg_format)
        assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))

        make_pkgdir_readable(sc)
        members = read_archive(archive)
        member = members["usr/share/p1153/data"]
        assert (member["mode"], member["uid"], member["gid"], member["mtime"]) == (
            0o640,
            1,
            1,
            FILE_MTIME,
        ), member
        if binpkg_format == "xpak":
            assert member["xattrs"].get("user.portuale_test") == "kept", member
        dir_member = members["var/lib/p1153"]
        assert (
            dir_member["mode"],
            dir_member["uid"],
            dir_member["gid"],
            dir_member["mtime"],
        ) == (0o750, 1, 1, DIR_MTIME), dir_member
        link_member = members["usr/share/p1153/link"]
        assert (link_member["uid"], link_member["gid"], link_member["mtime"]) == (
            1,
            1,
            LINK_MTIME,
        ), link_member

        ok(sc, [sc.emerge, "--unmerge", sc.atom])
        out = ok(sc, [sc.emerge, "--usepkgonly", f"={sc.atom}-1"])
        assert ">>> Emerging binary" in out, out

        installed = inspect(sc, data)
        assert (
            installed["mode"],
            installed["uid"],
            installed["gid"],
            installed["mtime"],
        ) == (0o640, 1, 1, FILE_MTIME), installed
        if binpkg_format == "xpak":
            assert installed["xattrs"].get("user.portuale_test") == "kept", installed
        assert read_text(sc, data) == "payload\n"
        dir_installed = inspect(sc, keepdir)
        assert (
            dir_installed["mode"],
            dir_installed["uid"],
            dir_installed["gid"],
        ) == (0o750, 1, 1), dir_installed
        link_installed = inspect(sc, link)
        assert (
            link_installed["uid"],
            link_installed["gid"],
            link_installed["mtime"],
        ) == (1, 1, LINK_MTIME), link_installed
    finally:
        cleanup(sc)


def test_hard_linked_files_stay_linked_through_quickpkg(emerge_binary, tmp_path):
    """Opposite: two CONTENTS names of one installed inode still come back as
    one inode (the metadata copy must not turn a hard link into a copy)."""
    body = (
        "\tdodir /usr/share/p1153h\n"
        '\tcd "${ED}"/usr/share/p1153h || die\n'
        "\techo payload > one || die\n"
        "\tln one two || die"
    )
    sc = setup(tmp_path, "p1153h", body)
    try:
        ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
        ok(sc, [sc.sestante, "quickpkg", sc.atom])
        collect_sestante_pkgdir(sc)
        ok(sc, [sc.emerge, "--unmerge", sc.atom])
        ok(sc, [sc.emerge, "--usepkgonly", f"={sc.atom}-1"])
        one = inspect(sc, sc.root / "usr/share/p1153h/one")
        two = inspect(sc, sc.root / "usr/share/p1153h/two")
        assert (one["dev"], one["ino"]) == (two["dev"], two["ino"])
        assert one["nlink"] == 2
        assert read_text(sc, sc.root / "usr/share/p1153h/one") == "payload\n"
        assert read_text(sc, sc.root / "usr/share/p1153h/two") == "payload\n"
    finally:
        cleanup(sc)
