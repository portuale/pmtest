"""Backlog #1346: an invalid installed `SLOT` makes a package collide with itself.

Portage 327efffc9 translates an invalid stored `SLOT` to `"0"` in
`aux_get` (`lib/portage/dbapi/vartree.py`, `_get_slot_re`) and in
`dblink.treewalk` adds the same installed CPV to `others_in_slot` even
when its recorded slot differs (`if self.mycpv not in slot_matches and
cpv_exists(self.mycpv): slot_matches.append(self.mycpv)`), so reinstalling
leaves the old instance's files owned and replaces it. The atlas scenario
`g20_badslot` (`invalid SLOT in the installed entry`, step 2, `emerge
--oneshot dev-libs/g20bs`, 2026-12-24) recorded Portage rc 0 with SLOT
updated to 2 and portuale rc 1 "file collisions".

The warning names the damaged entry (`!!! Invalid db entry: <path>`), as
Portage's `invalidentry` (`vartree.py`) does for a broken installed entry;
a healthy entry gives no warning.

Temporary roots and a generated repository. The oracle is the exit status,
the warning words, the installed database and the merged file.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG = f"{CATEGORY}/p1346"


def _write_ebuild(repo, name, version, slot):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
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
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _make_env(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, "p1346", "1", "2")
    write_repo_categories(repo)
    return root, env


def test_invalid_installed_slot_is_reinstalled_with_a_warning(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    entry = root / "var/db/pkg" / CATEGORY / "p1346-1"
    (entry / "SLOT").write_bytes(b"!!\n")
    (entry / "metadata").unlink(missing_ok=True)

    rc, out = _emerge(emerge_binary, env, "--oneshot", PKG)
    assert rc == 0, out
    assert _installed(root, "p1346-1"), out
    assert (entry / "SLOT").read_text().strip() == "2", out
    assert (root / "usr/share/p1346/v").read_text() == "1\n", out
    assert "Invalid db entry" in out, out
    assert "var/db/pkg/dev-libs/p1346-1" in out, out


def test_healthy_reinstall_gives_no_warning(tmp_path, emerge_binary):
    """Opposite: a healthy installed entry gives no warning."""
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", PKG)
    assert rc == 0, out
    assert _installed(root, "p1346-1"), out
    assert (root / "usr/share/p1346/v").read_text() == "1\n", out
    assert "Invalid db entry" not in out, out
