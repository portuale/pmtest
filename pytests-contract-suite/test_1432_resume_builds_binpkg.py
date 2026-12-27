"""Backlog #1432: `emerge --resume` builds the binary package it is asked for.

Portage 327efffc9 `_emerge/Scheduler.py` reads `--buildpkg` from the merged
`myopts` and `FEATURES=buildpkg` from the configuration; a source merge with
either builds the binpkg before installing (atlas fixture
`g26_resume_buildpkg`, run 1: `>>> Creating binpkg` and the archive in
`$PKGDIR`). Portuale passed `buildpkg: None` to both resume merge loops, so
neither `FEATURES=buildpkg` nor `--buildpkg` had an effect.

Temporary roots and a generated repository. The oracle is the `$PKGDIR`
archive, the installed database and the output.
"""

import hashlib

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)

BAD = "p1432bad"
GOOD = "p1432a"


def _failing_ebuild(repo, name):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        'src_compile() { die "boom"; }\n'
        "src_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n}\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=compile install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _failing_ebuild(repo, BAD)
    _ebuild(repo, GOOD, "1")
    return root, env


def _binpkgs(path):
    return [
        p for p in path.rglob(f"{GOOD}-1.*")
        if p.name != "Packages" and not p.name.endswith(".tmp")
    ]


def test_resume_builds_a_binpkg_under_features_buildpkg(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    make_conf = tmp_path / "cfg/etc/portage/make.conf"
    make_conf.write_text(
        make_conf.read_text() + 'FEATURES="${FEATURES} buildpkg"\n'
    )
    rc, out = _emerge(
        emerge_binary, env, "--color=n", f"{CATEGORY}/{BAD}", f"{CATEGORY}/{GOOD}"
    )
    assert rc == 1, out

    rc, out = _emerge(emerge_binary, env, "--resume", "--skipfirst", "--color=n")
    assert rc == 0, out
    assert _installed(root, f"{GOOD}-1"), out
    assert _binpkgs(tmp_path / "pkgdir"), out
    assert "Creating binpkg" in out, out


def test_resume_builds_a_binpkg_with_cli_buildpkg(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n", f"{CATEGORY}/{BAD}", f"{CATEGORY}/{GOOD}"
    )
    assert rc == 1, out

    rc, out = _emerge(
        emerge_binary, env, "--resume", "--skipfirst", "--buildpkg", "--color=n"
    )
    assert rc == 0, out
    assert _installed(root, f"{GOOD}-1"), out
    assert _binpkgs(tmp_path / "pkgdir"), out
    assert "Creating binpkg" in out, out


def test_resume_without_buildpkg_merges_no_binpkg(emerge_binary, tmp_path):
    """Opposite: without FEATURES=buildpkg or --buildpkg no binpkg is made."""
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n", f"{CATEGORY}/{BAD}", f"{CATEGORY}/{GOOD}"
    )
    assert rc == 1, out

    rc, out = _emerge(emerge_binary, env, "--resume", "--skipfirst", "--color=n")
    assert rc == 0, out
    assert _installed(root, f"{GOOD}-1"), out
    assert not _binpkgs(tmp_path / "pkgdir"), out
