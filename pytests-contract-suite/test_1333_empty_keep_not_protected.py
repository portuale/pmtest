"""Backlog #1333: an empty `.keep*` marker is not config-protected.

Portage 327efffc9 (`lib/portage/dbapi/vartree.py`, `dblink.mergeme`) clears
`protected` for a regular source file of size 0 whose destination basename
starts with `.keep`, so the marker overwrites directly instead of leaving a
`._cfg0000_*.keep*` sibling for review. The atlas `g17_config keep` scenario
(2026-12-24) recorded Portage updating `/etc/.keep_a` and Portuale leaving
the user's file beside `._cfg0000_.keep_a`.

The control keeps Portage's two other conditions: a non-empty `.keep*`
source and an empty source not named `.keep*` remain config-protected and
leave the user's file and the `._cfg0000_` update.

Temporary roots and a generated repository. The oracle is the exit status
and the live files.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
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


def _make_env(tmp_path, name, install_body):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, name, "1", install_body)
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text() + 'CONFIG_PROTECT="/etc"\n')
    return root, env


def test_empty_keep_marker_overwrites_without_a_cfg_file(tmp_path, emerge_binary):
    root, env = _make_env(
        tmp_path,
        "p1333a",
        'dodir /etc\n: > "${ED}/etc/.keep_a"',
    )
    (root / "etc").mkdir(parents=True)
    (root / "etc/.keep_a").write_text("user\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1333a-1")
    assert rc == 0, out
    assert (root / "etc/.keep_a").read_text() == "", out
    assert not (root / "etc/._cfg0000_.keep_a").exists(), out


def test_non_empty_keep_marker_is_still_protected(tmp_path, emerge_binary):
    root, env = _make_env(
        tmp_path,
        "p1333b",
        'dodir /etc\necho pkg > "${ED}/etc/.keep_b"',
    )
    (root / "etc").mkdir(parents=True)
    (root / "etc/.keep_b").write_text("user\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1333b-1")
    assert rc == 0, out
    assert (root / "etc/.keep_b").read_text() == "user\n", out
    assert (root / "etc/._cfg0000_.keep_b").read_text() == "pkg\n", out


def test_empty_file_not_named_keep_is_still_protected(tmp_path, emerge_binary):
    root, env = _make_env(
        tmp_path,
        "p1333c",
        'dodir /etc\n: > "${ED}/etc/empty.conf"',
    )
    (root / "etc").mkdir(parents=True)
    (root / "etc/empty.conf").write_text("user\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1333c-1")
    assert rc == 0, out
    assert (root / "etc/empty.conf").read_text() == "user\n", out
    assert (root / "etc/._cfg0000_empty.conf").read_text() == "", out
