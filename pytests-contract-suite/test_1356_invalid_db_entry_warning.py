"""Backlog #1356: no "Invalid db entry" warning for a broken installed entry.

Portage 327efffc9 prints `!!! Invalid db entry: <path>` for a VDB entry
whose directory name is not a valid `category/package-version`:
`vardbapi._iter_cpv_all` (`lib/portage/dbapi/vartree.py`) catches
`InvalidData` from `_pkg_str` and calls `invalidentry`, which prints
`!!! Invalid db entry: <path>` (`lib/portage/dbapi/__init__.py`,
`invalidentry`). The atlas scenario `g20_corrupt` (`invalid dir name`,
step 3, `emerge -puDN @world`, 2026-12-24) recorded Portage printing that
line for `@/root/var/db/pkg/dev-libs/junk` and portuale staying silent.

The opposite is a healthy installed set: no "Invalid db entry" warning.

Temporary roots and a generated repository. The oracle is the exit status,
the message words and the installed database.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG = f"{CATEGORY}/p1356"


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
    _write_ebuild(repo, "p1356", "1")
    _write_ebuild(repo, "p1356", "2")
    write_repo_categories(repo)
    return root, env


def _prepare(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{PKG}\n")
    return root, env, out


def test_invalid_db_entry_is_named(tmp_path, emerge_binary):
    root, env, _ = _prepare(tmp_path, emerge_binary)
    (root / "var/db/pkg" / CATEGORY / "junk").mkdir()

    rc, out = _emerge(emerge_binary, env, "-puDN", "@world")
    assert rc == 0, out
    assert "Invalid db entry" in out, out
    assert "var/db/pkg/dev-libs/junk" in out, out


def test_healthy_installed_set_gives_no_warning(tmp_path, emerge_binary):
    """Opposite: a healthy installed set gives no warning."""
    root, env, _ = _prepare(tmp_path, emerge_binary)
    assert _installed(root, "p1356-1")
    rc, out = _emerge(emerge_binary, env, "-puDN", "@world")
    assert rc == 0, out
    assert "Invalid db entry" not in out, out
