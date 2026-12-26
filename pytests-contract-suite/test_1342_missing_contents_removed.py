"""Backlog #1342: an installed entry without `CONTENTS` cannot be removed.

Portage 327efffc9 (the atlas's pinned tree) removes the VDB entry and
returns 0 when `CONTENTS` is missing: `dblink.getcontents()`
(`lib/portage/dbapi/vartree.py`) returns an empty dict on `ENOENT`, so the
package owns no recorded files and the removal proceeds. The atlas
scenario `g20_corrupt` (`no CONTENTS`, step 5, `emerge --unmerge
dev-libs/g20ka`, 2026-12-24) recorded Portage rc 0 with the entry gone and
portuale rc 1 with "not installed (No such file or directory)".

The warning names the damaged entry as Portage's `invalidentry`
(`lib/portage/dbapi/vartree.py`) does for a broken installed entry
(`!!! Invalid db entry: <path>`); a healthy entry gives no warning.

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

PKG = f"{CATEGORY}/p1342"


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
    _write_ebuild(repo, "p1342", "1")
    _write_ebuild(repo, "p1342", "2")
    write_repo_categories(repo)
    return root, env


def test_an_entry_without_contents_is_removed_with_a_warning(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    entry = root / "var/db/pkg" / CATEGORY / "p1342-1"
    (entry / "CONTENTS").unlink()

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert not entry.exists(), out
    assert "Invalid db entry" in out, out
    assert "var/db/pkg/dev-libs/p1342-1" in out, out


def test_healthy_entry_removal_gives_no_warning(tmp_path, emerge_binary):
    """Opposite: a healthy installed entry gives no warning."""
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert not _installed(root, "p1342-1"), out
    assert "Invalid db entry" not in out, out
    assert not (root / "usr/share/p1342/v").exists(), out
