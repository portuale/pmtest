"""Backlog #1350: print Portage's pending config-file notice after a merge.

Portage 327efffc9 (`lib/_emerge/post_emerge.py:153`,
`lib/_emerge/chk_updated_cfg_files.py`, `lib/portage/util/__init__.py`,
`find_updated_config_files`) scans the protected directories for
`._cfg????_*` files after a merge that changed the vdb and prints the
`IMPORTANT: config file ... needs updating.` notice plus the man-page
pointer. The atlas `g20_cfgnotice` scenario (2026-12-24) recorded Portgage
printing it and Portuale printing nothing.

The controls are a merge that leaves no `._cfg` file (no notice) and the
count form for two pending updates in one protected directory.

Temporary roots and a generated repository. The oracle is the exit status
and the notice text.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)


def _write_ebuild(repo, name, body):
    pf = f"{name}-1"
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


def _make_env(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(
        repo,
        "p1350a",
        'dodir /etc\necho a > "${ED}/etc/a.conf"\n'
        'echo b > "${ED}/etc/b.conf"',
    )
    _write_ebuild(
        repo,
        "p1350b",
        'dodir /usr/share/p1350b\necho other > "${ED}/usr/share/p1350b/f"',
    )
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text() + 'CONFIG_PROTECT="/etc"\n')
    return root, env


def test_pending_config_update_prints_the_important_notice(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1350a-1")
    assert rc == 0, out
    (root / "etc/a.conf").write_text("mine\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1350a-1")
    assert rc == 0, out
    assert (root / "etc/._cfg0000_a.conf").exists(), out
    assert (
        f"* IMPORTANT: config file '{root / 'etc/a.conf'}' needs updating." in out
    ), out
    assert (
        "* See the CONFIGURATION FILES and CONFIGURATION FILES UPDATE TOOLS" in out
    ), out
    assert (
        "* sections of the emerge man page to learn how to update config files."
        in out
    ), out

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1350b-1")
    assert rc == 0, out
    assert (
        f"* IMPORTANT: config file '{root / 'etc/a.conf'}' needs updating." in out
    ), out


def test_two_pending_config_updates_use_the_count_form(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1350a-1")
    assert rc == 0, out
    (root / "etc/a.conf").write_text("mine\n")
    (root / "etc/b.conf").write_text("mine\n")

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1350a-1")
    assert rc == 0, out
    assert (root / "etc/._cfg0000_a.conf").exists(), out
    assert (root / "etc/._cfg0000_b.conf").exists(), out
    assert (
        f"* IMPORTANT: 2 config files in '{root / 'etc'}' need updating." in out
    ), out


def test_merge_without_pending_config_files_prints_no_notice(
    tmp_path, emerge_binary
):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1350b-1")
    assert rc == 0, out
    assert "needs updating" not in out, out
