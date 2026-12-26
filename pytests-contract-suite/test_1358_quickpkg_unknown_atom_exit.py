"""Backlog #1358: a missing atom among good ones gives a non-zero exit.

Expected behaviour, from real Portage 327efffc9 (`bin/quickpkg`,
`quickpkg_atom` and `quickpkg_main`): an atom that matches nothing is
reported (`Could not find anything to match ...` / `no match for ...`) and
the good atoms are still packed, then the run exits non-zero (Portage exits
1 here). Portuale packed the good package but exited 0, so a script could
not tell that one requested package was not packed. Observed in the
`../portage-atlas` scenario `g20_quickpkg` run 10 against Portage
327efffc9, 2026-12-24.

Temporary root and generated repository; the PM runs as root through
`sudo -n`. The oracle is the exit status, the output words and the archive
still written for the good atom.
"""

from quickpkg_staging_support import (
    CATEGORY,
    cleanup,
    collect_sestante_pkgdir,
    ok,
    run,
    setup,
)

NAME = "p1358"
BODY = (
    f"\tinsinto /usr/share/{NAME}\n"
    "\techo data > data; doins data || die"
)


def _setup(tmp_path):
    sc = setup(tmp_path, NAME, BODY)
    ok(sc, [sc.emerge, "--oneshot", f"={sc.atom}-1"])
    return sc


def test_unknown_atom_among_good_ones_exits_nonzero(tmp_path, emerge_binary):
    sc = _setup(tmp_path)
    try:
        rc, out = run(
            sc, [sc.sestante, "quickpkg", "dev-libs/nothere", sc.atom]
        )
        assert rc == 1, out
        assert "no match for 'dev-libs/nothere'" in out, out
        assert f" - {sc.atom}-1:" in out, out
        collect_sestante_pkgdir(sc)
        archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
        assert archive.is_file(), sorted(p.name for p in sc.pkgdir.rglob("*"))
    finally:
        cleanup(sc)


def test_all_good_atoms_still_exits_zero(tmp_path, emerge_binary):
    """Opposite: a run whose every atom matched exits 0 and packs the package."""
    sc = _setup(tmp_path)
    try:
        out = ok(sc, [sc.sestante, "quickpkg", sc.atom])
        assert f" - {sc.atom}-1:" in out, out
        collect_sestante_pkgdir(sc)
        archive = sc.pkgdir / CATEGORY / f"{sc.pf}.gpkg.tar"
        assert archive.is_file(), out
    finally:
        cleanup(sc)
