"""Backlog #1343: one non-UTF-8 byte in `CONTENTS` blocks removal and upgrade.

Portage 327efffc9 reads `CONTENTS` with `open(..., encoding="utf-8",
errors="replace")` (`lib/portage/dbapi/vartree.py`, `dblink.getcontents`),
so an invalid byte becomes U+FFFD and the removal/upgrade carries on. The
atlas scenario `g20_corrupt` (`one latin-1 byte`, step 5, `emerge
--unmerge dev-libs/g20ka`, 2026-12-24) recorded Portage rc 0 with the entry
gone and portuale rc 1 "not installed (stream did not contain valid
UTF-8)". Its upgrade step records the same failure.

The warning names the damaged entry (`!!! Invalid db entry: <path>`), as
Portage's `invalidentry` (`vartree.py`) does for a broken installed entry;
a healthy entry gives no warning.

Temporary roots and a generated repository. The oracle is the exit status,
the warning words and the installed database.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG = f"{CATEGORY}/p1343"


def _write_ebuild(repo, name, version):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        f"\tdodir /usr/share/{name}\n"
        f'\techo {version} > "${{ED}}/usr/share/{name}/v"\n'
        "}\n"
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


def _make_env(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, "p1343", "1")
    _write_ebuild(repo, "p1343", "2")
    write_repo_categories(repo)
    return root, env


def _add_bad_byte(root):
    entry = root / "var/db/pkg" / CATEGORY / "p1343-1"
    contents = (entry / "CONTENTS").read_bytes()
    (entry / "CONTENTS").write_bytes(contents + b"dir /usr/share/caf\xe9\n")
    return entry


def test_non_utf8_contents_does_not_block_removal(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    entry = _add_bad_byte(root)

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert not entry.exists(), out
    assert not (root / "usr/share/p1343/v").exists(), out
    assert "Invalid db entry" in out, out
    assert "var/db/pkg/dev-libs/p1343-1" in out, out


def test_non_utf8_contents_does_not_block_an_upgrade(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    _add_bad_byte(root)

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-2")
    assert rc == 0, out
    assert not _installed(root, "p1343-1"), out
    assert _installed(root, "p1343-2"), out
    assert (root / "usr/share/p1343/v").read_text() == "2\n", out
    assert "Invalid db entry" in out, out
    assert "var/db/pkg/dev-libs/p1343-1" in out, out


def test_healthy_entry_gives_no_warning(tmp_path, emerge_binary):
    """Opposite: a healthy entry gives no warning."""
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert not _installed(root, "p1343-1"), out
    assert "Invalid db entry" not in out, out
