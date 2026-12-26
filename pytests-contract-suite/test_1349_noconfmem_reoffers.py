"""Backlog #1349: `emerge --noconfmem` re-offers a remembered config update.

Portage 327efffc9 (`lib/_emerge/actions.py:3095-3097`) sets
`settings["NOCONFMEM"] = "1"` for `--noconfmem`, and
`lib/portage/dbapi/vartree.py:5089-5092` makes `_protect` ignore the
`cfgfiledict` memory (`IGNORE = 1`), so an update already offered before is
written to a new `._cfgNNNN_` file again. Portuale recognized the option
only to reject it as not implemented (rc 2); the atlas `g17_config
noconfmem` scenario (2026-12-24) recorded Portage offering the update and
Portuale refusing the run.

The control is the same sequence without `--noconfmem`: the remembered
rejected update is not offered twice.

Temporary roots and a generated repository. The oracle is the exit status,
the live files and the flag's plan acceptance.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)


def _write_ebuild(repo, name, version, value):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        f'\tdodir /etc\necho {value} > "${{ED}}/etc/a.conf"\n'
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
    _write_ebuild(repo, "p1349a", "1", "one")
    _write_ebuild(repo, "p1349a", "2", "two")
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text() + 'CONFIG_PROTECT="/etc"\n')
    return root, env


def _remembered_rejection(root, env, emerge_binary):
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1349a-1")
    assert rc == 0, out
    (root / "etc/a.conf").write_text("user\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1349a-2")
    assert rc == 0, out
    cfg = root / "etc/._cfg0000_a.conf"
    assert cfg.read_text() == "two\n", out
    cfg.unlink()
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1349a-2")
    assert rc == 0, out
    assert not cfg.exists(), out


def test_noconfmem_reoffers_a_remembered_config_update(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    _remembered_rejection(root, env, emerge_binary)

    rc, out = _emerge(
        emerge_binary,
        env,
        "--oneshot",
        "--noconfmem",
        f"={CATEGORY}/p1349a-2",
    )
    assert rc == 0, out
    assert (root / "etc/._cfg0000_a.conf").read_text() == "two\n", out
    assert (root / "etc/a.conf").read_text() == "user\n", out


def test_noconfmem_is_accepted_in_a_plan(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "-p", "--noconfmem", f"={CATEGORY}/p1349a-1"
    )
    assert rc == 0, out
    assert "p1349a-1" in out, out


def test_without_noconfmem_the_remembered_update_stays_rejected(
    tmp_path, emerge_binary
):
    root, env = _make_env(tmp_path)
    _remembered_rejection(root, env, emerge_binary)

    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1349a-2")
    assert rc == 0, out
    assert not (root / "etc/._cfg0000_a.conf").exists(), out
    assert (root / "etc/a.conf").read_text() == "user\n", out
