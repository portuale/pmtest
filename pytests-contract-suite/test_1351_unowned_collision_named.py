"""Backlog #1351: unowned files are overwritten without a word.

Portuale's merge names them. Expected values come from Portage 327efffc9 (the
atlas's pinned tree), `lib/portage/dbapi/vartree.py` `dblink.treewalk`:
`_collision_protect` runs unconditionally (`vartree.py:4769`), and whenever
`collisions` is non-empty Portage reports them even when the merge proceeds
(`vartree.py:4857-4988`): it prints "This package will overwrite one or more
files that may belong to other packages", lists every colliding path, and when
not aborting ends with "Package '<cpv>' merged despite file collisions." Under
the default `FEATURES` (`protect-owned` on, `collision-protect` off) a stray
file no installed package owns has no owner, so the merge succeeds with rc 0
but the warning names it.

The atlas scenario `g17_collide` (`unowned collision, default FEATURES`, step
3) recorded Portage rc 0 with the warning above and
`@/root/usr/share/x/f` listed, while portuale merged the same file with no
message at all.

The opposite cases are a clean merge (no collision words at all) and a
collision with an installed owner, which still aborts under `protect-owned`
and names the owner and path.

Temporary roots and a generated repository. The oracle is the exit status,
the message words, the live files and the installed database.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)


def _write_ebuild(repo, name, version, body):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        f"src_install() {{\n{body}\n}}\n"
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


def _make_env(tmp_path, ebuilds):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name, version, body in ebuilds:
        _write_ebuild(repo, name, version, body)
    write_repo_categories(repo)
    return root, env


def test_unowned_files_overwritten_by_default_are_named(tmp_path, emerge_binary):
    body = (
        'dodir /usr/share/p1351\n'
        'echo new > "${ED}/usr/share/p1351/a"\n'
        'echo new > "${ED}/usr/share/p1351/b"'
    )
    root, env = _make_env(
        tmp_path, [("p1351a", "1", body)]
    )
    (root / "usr/share/p1351").mkdir(parents=True)
    (root / "usr/share/p1351/a").write_text("stray a\n")
    (root / "usr/share/p1351/b").write_text("stray b\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1351a-1")
    assert rc == 0, out
    assert "overwrite" in out, out
    assert "merged despite file collisions" in out, out
    assert "/usr/share/p1351/a" in out, out
    assert "/usr/share/p1351/b" in out, out
    assert (root / "usr/share/p1351/a").read_text() == "new\n", out
    assert (root / "usr/share/p1351/b").read_text() == "new\n", out
    assert _installed(root, "p1351a-1"), out


def test_clean_merge_stays_silent_about_collisions(tmp_path, emerge_binary):
    """Opposite: a fresh root has no collisions, so no warning appears."""
    body = 'dodir /usr/share/p1351\necho new > "${ED}/usr/share/p1351/a"'
    root, env = _make_env(tmp_path, [("p1351a", "1", body)])
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1351a-1")
    assert rc == 0, out
    assert "overwrite" not in out, out
    assert "file collisions" not in out, out
    assert (root / "usr/share/p1351/a").read_text() == "new\n", out


def test_owned_collision_still_aborts_under_protect_owned(tmp_path, emerge_binary):
    """Opposite: an owned collision keeps aborting and names owner and path."""
    root, env = _make_env(
        tmp_path,
        [
            (
                "p1351a",
                "1",
                'dodir /usr/share/p1351\necho a > "${ED}/usr/share/p1351/a"',
            ),
            (
                "p1351b",
                "1",
                'dodir /usr/share/p1351\necho b > "${ED}/usr/share/p1351/a"',
            ),
        ],
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1351a-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1351b-1")
    assert rc == 1, out
    assert "NOT merged due to file collisions" in out, out
    assert "dev-libs/p1351a-1" in out, out
    assert "/usr/share/p1351/a" in out, out
    assert (root / "usr/share/p1351/a").read_text() == "a\n", out
    assert not _installed(root, "p1351b-1"), out
