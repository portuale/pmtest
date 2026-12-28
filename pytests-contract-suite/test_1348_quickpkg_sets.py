"""Backlog #1348: `quickpkg @world` and other sets expand to their packages.

Expected behaviour, from real Portage 327efffc9 (`bin/quickpkg`,
`quickpkg_set`, and `lib/portage/_sets/`: `WorldSelectedSet` /
`WorldSelectedPackagesSet` for `@world`/`@selected`, `EverythingSet` for
`@installed`, and a file in `etc/portage/sets` for a user set): a set
argument names its member packages instead of reporting `no match`.
Observed in the `../portage-atlas` scenario `g20_quickpkg` runs 14 and 15
against Portage 327efffc9, 2026-12-24.

Temporary root and generated repository; the PM runs as root through
`sudo -n`. The oracle is the exit status, the output row and the archive
written for each package the set names.
"""

from quickpkg_staging_support import (
    CATEGORY,
    cleanup,
    collect_sestante_pkgdir,
    ok,
    run,
    setup,
)

NAME = "p1348"
BODY = (
    f"\tinsinto /usr/share/{NAME}\n"
    "\techo data > data; doins data || die"
)


def _setup(tmp_path):
    sc = setup(tmp_path, NAME, BODY)
    ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
    return sc


def _assert_packed(sc, out):
    assert f" - {sc.atom}-1:" in out, out
    assert "Packages can be found in" in out, out
    collect_sestante_pkgdir(sc)
    archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
    assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))


def test_world_set_expands_and_packs(tmp_path, emerge_binary):
    sc = _setup(tmp_path)
    try:
        (sc.root / "var/lib/portage/world").write_text(f"{sc.atom}\n")
        out = ok(sc, [sc.sestante, "quickpkg", "@world"])
        _assert_packed(sc, out)
    finally:
        cleanup(sc)


def test_installed_set_expands_and_packs(tmp_path, emerge_binary):
    sc = _setup(tmp_path)
    try:
        out = ok(sc, [sc.sestante, "quickpkg", "@installed"])
        _assert_packed(sc, out)
    finally:
        cleanup(sc)


def test_custom_set_file_expands_and_packs(tmp_path, emerge_binary):
    sc = _setup(tmp_path)
    try:
        sets_dir = sc.root / "etc/portage/sets"
        sets_dir.mkdir(parents=True, exist_ok=True)
        (sets_dir / "myset").write_text(f"{sc.atom}\n")
        out = ok(sc, [sc.sestante, "quickpkg", "@myset"])
        _assert_packed(sc, out)
    finally:
        cleanup(sc)


def test_plain_atom_still_packs_without_a_set(tmp_path, emerge_binary):
    """Opposite: a package atom on its own still packs exactly that package."""
    sc = _setup(tmp_path)
    try:
        out = ok(sc, [sc.sestante, "quickpkg", sc.atom])
        _assert_packed(sc, out)
    finally:
        cleanup(sc)


def test_a_missing_set_does_not_stop_the_other_arguments(tmp_path, emerge_binary):
    """The package is built, the set is named, and the status tells of it."""
    sc = _setup(tmp_path)
    try:
        rc, out = run(sc, [sc.sestante, "quickpkg", "@gone", sc.atom])
        assert rc == 1, out
        assert "set 'gone' not found; skipping @gone" in out, out
        _assert_packed(sc, out)
        rc, out = run(sc, [sc.sestante, "quickpkg", "@gone"])
        assert rc == 1, out
    finally:
        cleanup(sc)
