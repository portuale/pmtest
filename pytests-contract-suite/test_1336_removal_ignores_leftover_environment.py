"""Backlog #1336: removal reuses an environment left by an earlier removal.

Portage 327efffc9 (the atlas's pinned tree), scenario `g18_stale4`
(2026-12-24): an installed entry without `environment.bz2` falls back to
sourcing its ebuild (`lib/_emerge/EbuildPhase.py`,
`_async_start_exit`; `lib/_emerge/BinpkgEnvExtractor.py`). `dblink.unmerge`
first calls `prepare_build_dirs(cleanup=True)`
(`lib/portage/package/ebuild/prepare_build_dirs.py`), which removes a stale
`${T}` from an earlier run unless `keeptemp` is on. The atlas recorded
Portage's `pkg_prerm` seeing `STAMP=none` while portuale saw the earlier
install's `STAMP=first` left in `${T}/environment` by a failed removal.

The opposite keeps the saved environment: with `environment.bz2` present
the removal hook still sees the value saved at install time, even when
`${T}/environment` holds another value.

Temporary roots and a generated repository. The oracle is the value the
`pkg_prerm` hook records and the installed database.
"""

import bz2
import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

PKG = f"{CATEGORY}/p1336"


def _write_ebuild(repo, name, version, body):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
        f"{body}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install prerm setup\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _make_env(tmp_path, body):
    root, env = _scenario(tmp_path)
    _write_ebuild(tmp_path / "repo", "p1336", "1", body)
    write_repo_categories(tmp_path / "repo")
    return root, env


def test_missing_saved_environment_does_not_reuse_a_leftover_environment(
    tmp_path, emerge_binary
):
    root, env = _make_env(
        tmp_path,
        'pkg_setup() { STAMP=$(cat "${ROOT}/stamp"); }\n'
        'pkg_prerm() { echo "prerm STAMP=${STAMP:-none}" > "${ROOT}/prerm-ran"; '
        "[[ ${STAMP} != first ]] || die boom; }",
    )
    (root / "stamp").write_text("first")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out

    # An earlier failed removal seeded this entry's saved environment into
    # ${T}/environment; the entry later has no environment.bz2 of its own.
    entry = root / "var/db/pkg" / CATEGORY / "p1336-1"
    temp = tmp_path / "pt/portage/._unmerge_" / CATEGORY / "p1336-1" / "temp"
    temp.mkdir(parents=True, exist_ok=True)
    (temp / "environment").write_bytes(
        bz2.decompress((entry / "environment.bz2").read_bytes())
    )
    (entry / "environment.bz2").unlink()

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert (root / "prerm-ran").read_text().strip() == "prerm STAMP=none", out
    assert not entry.exists(), out


def test_saved_environment_still_wins_when_present(tmp_path, emerge_binary):
    """Opposite: a healthy saved environment still supplies the hook's values."""
    root, env = _make_env(
        tmp_path,
        'pkg_setup() { STAMP=$(cat "${ROOT}/stamp"); }\n'
        'pkg_prerm() { echo "prerm STAMP=${STAMP:-none}" > "${ROOT}/prerm-ran"; }',
    )
    (root / "stamp").write_text("first")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    temp = tmp_path / "pt/portage/._unmerge_" / CATEGORY / "p1336-1" / "temp"
    temp.mkdir(parents=True, exist_ok=True)
    (temp / "environment").write_text('STAMP="stale"\n')

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert (root / "prerm-ran").read_text().strip() == "prerm STAMP=first", out
    assert not _installed(root, "p1336-1"), out
