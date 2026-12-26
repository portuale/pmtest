"""Backlog #1322: two image files landing on one path via `lib64 -> lib`.

When `${D}` holds `usr/lib/f` and `usr/lib64/f` and `ROOT/usr/lib64` is a
symlink to `lib`, both entries write the same live path and one content is
lost with no report. Portuale checked only destinations already on `ROOT`,
so the two fresh image files never met.

Expected values come from Portage 327efffc9 (the atlas's pinned tree),
`lib/portage/dbapi/vartree.py`:
- `_collision_protect` groups image files and non-directory symlinks by
  `real_relative_path` (parent realpath + basename, `vartree.py:4050-4058`) and
  records pairs where `compare_files(..., skipped_types=("atime", "mtime",
  "ctime"))` finds differences (`vartree.py:4146-4162`; `compare_files` in
  `lib/portage/util/_compare_files.py` also treats one `(st_dev, st_ino)` pair
  as identical).
- `treewalk` aborts unconditionally on non-empty `internal_collisions`,
  before `FEATURES` gates, with "Package '<cpv>' has internal collisions
  between non-identical files" and "Package '<cpv>' NOT merged due to internal
  collisions between non-identical files." (`vartree.py:4803-4840`).
- The atlas scenario `g17_collide` (`internal collision lib/lib64`) recorded
  here on 2026-12-24: Portage rc 1, package not installed, `/usr/lib/f` absent;
  portuale rc 0 with both paths in `CONTENTS`.

Opposite cases (identical files — same inode or same content with different
mtime — and distinct filenames in the merged directory) are the cases
`compare_files` and `real_relative_paths` deliberately do not flag.

Temporary roots and a generated repository. The oracle is the exit status,
the message words, the live files and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG = f"{CATEGORY}/p1322a"


def _make_env(tmp_path, body):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    pf = "p1322a-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        f"src_install() {{\n{body}\n}}\n"
    )
    pkg_dir = repo / CATEGORY / "p1322a"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)
    (root / "usr/lib").mkdir(parents=True, exist_ok=True)
    (root / "usr/lib64").symlink_to("lib")
    return root, env


def test_nonidentical_files_via_lib64_abort_the_merge(emerge_binary, tmp_path):
    root, env = _make_env(
        tmp_path,
        'dodir /usr/lib /usr/lib64\n'
        'echo one > "${ED}/usr/lib/f"\n'
        'echo two > "${ED}/usr/lib64/f"',
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 1, out
    assert "internal collisions" in out, out
    assert "NOT merged due to internal collisions" in out, out
    assert "/usr/lib/f" in out, out
    assert "/usr/lib64/f" in out, out
    assert not _installed(root, "p1322a-1"), out
    assert not (root / "usr/lib/f").exists(), out


@pytest.mark.parametrize("shape", ["different_mtime", "hardlink"])
def test_identical_files_via_lib64_are_no_internal_collision(emerge_binary, tmp_path, shape):
    """Opposite: identical files differ only in mtime (or share one inode)."""
    if shape == "different_mtime":
        body = (
            'dodir /usr/lib /usr/lib64\n'
            'echo same > "${ED}/usr/lib/f"\n'
            'echo same > "${ED}/usr/lib64/f"\n'
            'touch -d @1000000 "${ED}/usr/lib/f"\n'
            'touch -d @2000000 "${ED}/usr/lib64/f"'
        )
    else:
        body = (
            'dodir /usr/lib /usr/lib64\n'
            'echo same > "${ED}/usr/lib/f"\n'
            'ln "${ED}/usr/lib/f" "${ED}/usr/lib64/f"'
        )
    root, env = _make_env(tmp_path, body)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    assert "internal collisions" not in out, out
    assert _installed(root, "p1322a-1"), out
    assert (root / "usr/lib/f").read_text() == "same\n", out


def test_distinct_filenames_via_lib64_both_merge(emerge_binary, tmp_path):
    """Opposite: same resolved directory, different names -> two live files."""
    root, env = _make_env(
        tmp_path,
        'dodir /usr/lib /usr/lib64\n'
        'echo one > "${ED}/usr/lib/f"\n'
        'echo two > "${ED}/usr/lib64/g"',
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    assert _installed(root, "p1322a-1"), out
    assert (root / "usr/lib/f").read_text() == "one\n", out
    assert (root / "usr/lib/g").read_text() == "two\n", out
