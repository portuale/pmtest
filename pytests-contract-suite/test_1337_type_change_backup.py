"""Backlog #1337: a file that becomes a directory, or the reverse, stops the merge.

Expected values come from Portage 327efffc9 (the atlas's pinned tree),
`lib/portage/dbapi/vartree.py` `dblink.mergeme`:

- a directory merging over a non-directory (not a symlink to a directory)
  renames the existing object to the first `<dest>.backup.NNNN` sibling and
  creates the directory there, printing "Installation of a directory is
  blocked by a file:" and "This file will be renamed to a different name:";
- a regular file merging over a directory keeps the directory and lands the
  file at the first `<dest>.backup.NNNN` sibling, printing "Installation of a
  regular file is blocked by a directory:" and "This file will be merged with
  a different name:".

The atlas scenarios `g19_dir` (file to directory, 2026-12-24) and `g19_dir2`
(`dir-to-file` and `file-to-dir-otheruse`, 2026-12-24) recorded Portage rc 0
with the new objects in place while portuale failed rc 1 ("File exists" /
"Is a directory").

The opposite keeps its current rule: a symlink merging over a directory still
lands at the first `dest.backup.NNNN` and the directory is kept.

Temporary roots and a generated repository. The oracle is the exit status,
the message words, the live files and the installed database.
"""

import hashlib
from pathlib import Path

import pytest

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


def _make_env(tmp_path, ebuilds, make_conf_extra=""):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name, version, body in ebuilds:
        _write_ebuild(repo, name, version, body)
    write_repo_categories(repo)
    if make_conf_extra:
        conf = tmp_path / "cfg/etc/portage/make.conf"
        conf.write_text(conf.read_text() + make_conf_extra)
    return root, env


@pytest.mark.parametrize(
    "make_conf_extra",
    ['CONFIG_PROTECT="/etc"\n', 'CONFIG_PROTECT="-*"\n'],
    ids=["protected", "unprotected"],
)
def test_directory_over_a_file_renames_the_file_to_a_backup(
    tmp_path, emerge_binary, make_conf_extra
):
    """File -> directory: Portage keeps every file under `/etc/d.backup.0000`."""
    root, env = _make_env(
        tmp_path,
        [
            ("p1337a", "1", 'dodir /etc\necho one > "${ED}/etc/d"'),
            (
                "p1337a",
                "2",
                'dodir /etc/d\necho two > "${ED}/etc/d/x"',
            ),
        ],
        make_conf_extra=make_conf_extra,
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1337a-1")
    assert rc == 0, out
    assert (root / "etc/d").read_text() == "one\n", out

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1337a-2")
    assert rc == 0, out
    assert "Installation of a directory is blocked by a file:" in out, out
    assert "This file will be renamed to a different name:" in out, out
    assert "d.backup.0000" in out, out
    assert (root / "etc/d").is_dir(), out
    assert (root / "etc/d/x").read_text() == "two\n", out
    assert (root / "etc/d.backup.0000").is_file(), out
    assert (root / "etc/d.backup.0000").read_text() == "one\n", out
    assert _installed(root, "p1337a-2"), out
    assert not _installed(root, "p1337a-1"), out


def test_file_over_a_directory_lands_at_a_backup_name(tmp_path, emerge_binary):
    """Directory -> file: the directory stays and the new file takes `.backup`."""
    root, env = _make_env(
        tmp_path,
        [
            (
                "p1337b",
                "1",
                'dodir /opt/p\necho one > "${ED}/opt/p/f"',
            ),
            ("p1337b", "2", 'dodir /opt\necho two > "${ED}/opt/p"'),
        ],
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1337b-1")
    assert rc == 0, out
    assert (root / "opt/p/f").read_text() == "one\n", out

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1337b-2")
    assert rc == 0, out
    assert "Installation of a regular file is blocked by a directory:" in out, out
    assert "This file will be merged with a different name:" in out, out
    assert "p.backup.0000" in out, out
    assert (root / "opt/p").is_dir(), out
    assert not (root / "opt/p/f").exists(), out
    assert (root / "opt/p.backup.0000").is_file(), out
    assert (root / "opt/p.backup.0000").read_text() == "two\n", out
    assert _installed(root, "p1337b-2"), out
    assert not _installed(root, "p1337b-1"), out


def test_symlink_over_a_directory_still_follows_its_current_rule(
    tmp_path, emerge_binary
):
    """Opposite: a symlink blocked by a directory keeps the directory and is
    merged at the first `dest.backup.NNNN` name (never overwrites it)."""
    root, env = _make_env(
        tmp_path,
        [
            (
                "p1337c",
                "1",
                'dodir /opt/q\necho q > "${ED}/opt/q/g"\n'
                'dosym q /opt/p',
            ),
        ],
    )
    (root / "opt/p").mkdir(parents=True)
    (root / "opt/p/user").write_text("u\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1337c-1")
    assert rc == 0, out
    assert "Installation of a symlink is blocked by a directory:" in out, out
    assert "This symlink will be merged with a different name:" in out, out
    assert "p.backup.0000" in out, out
    assert (root / "opt/p").is_dir(), out
    assert (root / "opt/p/user").read_text() == "u\n", out
    assert (root / "opt/p.backup.0000").is_symlink(), out
    assert (root / "opt/p.backup.0000").readlink() == Path("q"), out
    assert (root / "opt/q/g").read_text() == "q\n", out
    assert _installed(root, "p1337c-1"), out
