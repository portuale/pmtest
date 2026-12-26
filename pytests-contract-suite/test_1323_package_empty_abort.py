"""Backlog #1323: `PORTAGE_PACKAGE_EMPTY_ABORT` is ignored.

An empty upgrade removes all files of the installed package. Expected values
come from Portage 327efffc9 (the atlas's pinned tree),
`lib/portage/dbapi/vartree.py` `dblink.treewalk` (`vartree.py:4693-4739`):
with `PORTAGE_PACKAGE_EMPTY_ABORT == "1"`, no regular file or non-directory
symlink in the image (`not filelist and not linklist`), and an installed
same-slot package that has files, the merge aborts (rc 1) and prints:

- "The '<new cpv>' package will not install any files, but the currently
  installed '<old cpv>' package has the following files:"
- every installed path, "package <new cpv> NOT merged", and the hint to set
  `PORTAGE_PACKAGE_EMPTY_ABORT="0"` in `/etc/portage/make.conf`.

The atlas scenario `g17_collide` (`EMPTY_ABORT`, run `scenarios/merge.py`,
2026-12-24) recorded Portage rc 1 on `=dev-libs/a-2` with `a-1` still
installed and `/usr/share/x/f` still holding its content, while portuale
merged `a-2` with rc 0 and removed `/usr/share/x/f` (step 9).

The opposite cases are the other values ("0" or unset, where the empty
upgrade proceeds and removes the old files) and an upgrade whose image does
contain a file (not empty).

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

PKG = f"{CATEGORY}/p1323"
PATH = "/usr/share/p1323/f"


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


def _make_env(tmp_path, new_body, abort_value=None):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, "p1323", "1", f'dodir /usr/share/p1323\n'
                   f'echo old > "${{ED}}{PATH}"')
    _write_ebuild(repo, "p1323", "2", new_body)
    write_repo_categories(repo)
    if abort_value is not None:
        conf = tmp_path / "cfg/etc/portage/make.conf"
        conf.write_text(
            conf.read_text() + f'PORTAGE_PACKAGE_EMPTY_ABORT="{abort_value}"\n'
        )
    return root, env


EMPTY_BODY = ":"


def test_empty_upgrade_aborts_when_portage_package_empty_abort_is_1(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path, EMPTY_BODY, abort_value="1")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    assert (root / PATH.lstrip("/")).read_text() == "old\n", out

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-2")
    assert rc == 1, out
    assert "The 'dev-libs/p1323-2' package will not install any files" in out, out
    assert "currently installed 'dev-libs/p1323-1' package" in out, out
    assert PATH in out, out
    assert "package dev-libs/p1323-2 NOT merged" in out, out
    assert 'PORTAGE_PACKAGE_EMPTY_ABORT="0"' in out, out
    assert (root / PATH.lstrip("/")).read_text() == "old\n", out
    assert _installed(root, "p1323-1"), out
    assert not _installed(root, "p1323-2"), out


@pytest.mark.parametrize("value", [None, "0"])
def test_empty_upgrade_merges_when_abort_is_off(tmp_path, emerge_binary, value):
    root, env = _make_env(tmp_path, EMPTY_BODY, abort_value=value)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-2")
    assert rc == 0, out
    assert "will not install any files" not in out, out
    assert not (root / PATH.lstrip("/")).exists(), out
    assert not _installed(root, "p1323-1"), out
    assert _installed(root, "p1323-2"), out


def test_upgrade_with_a_file_merges_even_when_abort_is_1(tmp_path, emerge_binary):
    """Opposite: an image with a regular file is not empty, so no abort."""
    body = 'dodir /usr/share/p1323\necho new > "${ED}/usr/share/p1323/new"'
    root, env = _make_env(tmp_path, body, abort_value="1")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-2")
    assert rc == 0, out
    assert "will not install any files" not in out, out
    assert not (root / PATH.lstrip("/")).exists(), out
    assert (root / "usr/share/p1323/new").read_text() == "new\n", out
    assert _installed(root, "p1323-2"), out
