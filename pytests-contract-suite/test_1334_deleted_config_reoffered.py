"""Backlog #1334: a deleted config file's offered update is not remembered.

Portage 327efffc9 (`lib/portage/dbapi/vartree.py`, `dblink._protect`): when
the live destination is missing and the previous instance owned the path,
`force = True` diverts the new content to `._cfgNNNN_<name>`, but the
`if protected and dest_mode is not None:` block that writes `cfgfiledict`
is skipped. After the user removes the `._cfg` file and recreates the
config file, a re-merge offers `._cfg0000_` again. The atlas `g17_config2`
scenario (2026-12-24) showed Portuelle writing the path into
`/var/lib/portage/config` at the missing-destination merge and then
offering nothing after the file was recreated.

The control is the surviving-file case: a rejected update of a file that
never disappeared is remembered and is not offered a second time.

Temporary roots and a generated repository. The oracle is the exit status,
the live files and `/var/lib/portage/config`.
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
    _write_ebuild(repo, "p1334a", "1", "one")
    _write_ebuild(repo, "p1334a", "2", "two")
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text() + 'CONFIG_PROTECT="/etc"\n')
    return root, env


def test_recreated_config_file_is_offered_the_update_again(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1334a-1")
    assert rc == 0, out

    (root / "etc/a.conf").unlink()
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1334a-2")
    assert rc == 0, out
    cfg = root / "etc/._cfg0000_a.conf"
    assert cfg.read_text() == "two\n", out
    confmem = root / "var/lib/portage/config"
    assert "/etc/a.conf" not in (confmem.read_text() if confmem.exists() else ""), out

    cfg.unlink()
    (root / "etc/a.conf").write_text("user\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1334a-2")
    assert rc == 0, out
    assert (root / "etc/._cfg0000_a.conf").read_text() == "two\n", out
    assert (root / "etc/a.conf").read_text() == "user\n", out


def test_rejected_update_of_a_surviving_file_stays_remembered(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1334a-1")
    assert rc == 0, out

    (root / "etc/a.conf").write_text("user\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1334a-2")
    assert rc == 0, out
    cfg = root / "etc/._cfg0000_a.conf"
    assert cfg.read_text() == "two\n", out

    cfg.unlink()
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1334a-2")
    assert rc == 0, out
    assert not (root / "etc/._cfg0000_a.conf").exists(), out
    assert (root / "etc/a.conf").read_text() == "user\n", out
