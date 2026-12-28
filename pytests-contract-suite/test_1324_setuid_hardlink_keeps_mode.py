"""Backlog #1324: a setuid file with a hard link outside the package keeps its mode when removed or upgraded.

Expected values come from two places. Portage 327efffc9 (the atlas's
pinned tree) `lib/portage/dbapi/vartree.py` `_unmerge_pkgfiles` `unlink()`
(`vartree.py:2902-2917`) removes permissions before unlinking a
non-symlink "to ensure that any hardlinks to suid/sgid files are rendered
harmless". Portage's blanket `chmod(0)` also turns an ordinary file's
remaining hard link to mode 000, which the pilot report records as a
Portage defect ("Better in Portuale: a user's hard link keeps its mode on
removal (Portage leaves it 000)"). The charter instead asks for a healthy
installation: portuale drops only the set-user-ID and set-group-ID bits
when another hard link keeps the inode alive (`st_nlink > 1`), leaving the
other mode bits as they were, and ordinary files untouched. The atlas
scenarios `g18_files` (`suid-hardlink`) and `g17_collide` (`suid`, run
2026-12-24) showed portuale leaving the outside link 04755 after removal
or upgrade, while Portage aborted with "suid/sgid file(s) with suspicious
hardlink(s)" (rc 1).

Temporary roots and a generated repository. The oracle is the exit status,
the live files, their modes and the installed database.
"""

import hashlib
import os
import stat

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)
from test_1167_remote_unmerge import _mrg

PKG = f"{CATEGORY}/p1324"
LINK = "keep-hardlink"


def _write_ebuild(repo, version, body):
    pf = f"p1324-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        f"src_install() {{\n{body}\n}}\n"
    )
    pkg_dir = repo / CATEGORY / "p1324"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _body(content, mode):
    return (
        'dodir /usr/bin\n'
        f'echo {content} > "${{ED}}/usr/bin/s"\n'
        f'fperms {mode} /usr/bin/s'
    )


def _make_env(tmp_path, versions):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for version, body in versions:
        _write_ebuild(repo, version, body)
    write_repo_categories(repo)
    return root, env


def _mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.mark.parametrize(
    ("ebuild_mode", "expected"),
    [("4755", 0o755), ("2755", 0o755), ("6755", 0o755)],
)
def test_removing_package_drops_setid_from_hardlink_outside(
    emerge_binary, tmp_path, ebuild_mode, expected
):
    root, env = _make_env(tmp_path, [("1", _body("old", ebuild_mode))])
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    live = root / "usr/bin/s"
    outside = root / LINK
    os.link(live, outside)
    assert _mode(outside) == int(ebuild_mode, 8), out

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert not _installed(root, "p1324-1"), out
    assert not live.exists(), out
    assert outside.read_text() == "old\n", out
    assert _mode(outside) == expected, out


def test_upgrading_package_drops_setid_from_hardlink_outside(emerge_binary, tmp_path):
    root, env = _make_env(
        tmp_path,
        [("1", _body("old", "4755")), ("2", _body("new", "4755"))],
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    live = root / "usr/bin/s"
    outside = root / LINK
    os.link(live, outside)

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-2")
    assert rc == 0, out
    assert not _installed(root, "p1324-1"), out
    assert _installed(root, "p1324-2"), out
    assert live.read_text() == "new\n", out
    assert _mode(live) == 0o4755, out
    assert outside.read_text() == "old\n", out
    assert _mode(outside) == 0o755, out


@pytest.mark.parametrize("action", ["remove", "upgrade"])
def test_ordinary_hardlink_keeps_its_mode(emerge_binary, tmp_path, action):
    """Opposite: a file without set-id bits keeps every mode bit."""
    versions = [("1", _body("old", "0755"))]
    if action == "upgrade":
        versions.append(("2", _body("new", "0755")))
    root, env = _make_env(tmp_path, versions)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    live = root / "usr/bin/s"
    outside = root / LINK
    os.link(live, outside)
    assert _mode(outside) == 0o755, out

    if action == "remove":
        rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    else:
        rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-2")
    assert rc == 0, out
    if action == "remove":
        assert not live.exists(), out
        assert outside.read_text() == "old\n", out
    else:
        assert live.read_text() == "new\n", out
        assert _mode(live) == 0o755, out
    assert _mode(outside) == 0o755, out


def test_a_remote_merge_drops_setid_from_hardlink_outside(
    emerge_binary, mrg_binary, tmp_path
):
    client, env = _make_env(
        tmp_path,
        [("1", _body("old", "4755")), ("2", _body("new", "4755"))],
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--buildpkgonly", f"={PKG}-2")
    assert rc == 0, out
    (binpkg,) = [p for p in (tmp_path / "pkgdir").rglob("p1324-2*") if p.is_file()]
    live = client / "usr/bin/s"
    outside = client / LINK
    os.link(live, outside)
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)

    rc, _, out = _mrg(
        mrg_binary, dict(env, ROOT=str(server)), tmp_path, client,
        "--remote-binpkg", str(binpkg),
    )
    assert rc == 0, out
    assert live.read_text() == "new\n", out
    assert _mode(live) == 0o4755, out
    assert outside.read_text() == "old\n", out
    assert _mode(outside) == 0o755, out
