"""Backlog #1327: removing a package updates the generated environment.

`PATH`, `LDPATH` and `CONFIG_PROTECT` entries of removed packages stayed in
`/etc/profile.env`, `/etc/csh.env`, `/etc/environment.d/10-gentoo-env.conf`
and `/etc/ld.so.conf` after `emerge --unmerge`. Portage 3.0.84 calls
`env_update()` at the end of `dblink.unmerge()` when the package's
`CONTENTS` is non-empty (`lib/portage/dbapi/vartree.py`, `dblink.unmerge`),
so the generated files reflect the remaining `/etc/env.d` files.

The premise is the atlas `g19_env stack` scenario (2026-12-24): removing
`f-1` left `/opt/l2`, `nano` and `/opt/z` behind in Portuale while Portage
dropped them, and removing the last package left Portage with only the
generated headers.

Temporary roots and a generated repository. The oracle is the generated
files after each unmerge; the control test removes a package with no
`env.d` entry and expects the generated files to stay as they are.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)
from test_1325_env_d_colon_and_space_separated import envd_ebuild

ENV_FILES = (
    "etc/profile.env",
    "etc/csh.env",
    "etc/environment.d/10-gentoo-env.conf",
    "etc/ld.so.conf",
)


def _plain_ebuild(repo, name):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\nsrc_install() {\n"
        '\tdodir /usr/share/' + name + "\n"
        '\techo x > "${ED}/usr/share/' + name + '/f"\n'
        "}\n"
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path, emerge_binary, with_plain=False):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    envd_ebuild(
        repo,
        "p1327e",
        {
            "50x": 'PATH="/usr/bin:/a:/b"\nCONFIG_PROTECT="/opt/x /opt/y"\n'
            "EDITOR=vi\nLDPATH=/opt/l1"
        },
    )
    envd_ebuild(
        repo,
        "p1327f",
        {
            "60y": 'PATH="/usr/bin:/b:/c"\nCONFIG_PROTECT="/opt/y /opt/z"\n'
            "EDITOR=nano\nLDPATH=/opt/l2\nEMPTY=\"\""
        },
    )
    if with_plain:
        _plain_ebuild(repo, "p1327g")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1327f-1")
    assert rc == 0, out
    return root, env


def test_unmerge_regenerates_the_generated_environment(emerge_binary, tmp_path):
    root, env = _setup(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1327e-1")
    assert rc == 0, out
    profile = (root / "etc/profile.env").read_text()
    assert "export EDITOR='nano'" in profile, profile
    assert "export LDPATH" not in profile, profile
    assert "export PATH='/usr/bin:/a:/b:/c'" in profile, profile
    assert "/opt/l1" in (root / "etc/ld.so.conf").read_text()

    rc, out = _emerge(emerge_binary, env, "--unmerge", f"={CATEGORY}/p1327f-1")
    assert rc == 0, out
    assert not _installed(root, "p1327f-1"), out

    profile = (root / "etc/profile.env").read_text()
    assert "export EDITOR='vi'" in profile, profile
    assert "nano" not in profile, profile
    assert "export CONFIG_PROTECT='/opt/x /opt/y'" in profile, profile
    assert "/opt/z" not in profile, profile
    assert "export PATH='/usr/bin:/a:/b'" in profile, profile
    assert "/c" not in profile, profile
    assert "EMPTY" not in profile, profile
    csh = (root / "etc/csh.env").read_text()
    assert "setenv EDITOR 'vi'" in csh, csh
    assert "nano" not in csh, csh
    assert "setenv CONFIG_PROTECT '/opt/x /opt/y'" in csh, csh
    systemd = (root / "etc/environment.d/10-gentoo-env.conf").read_text()
    assert "EDITOR=vi\n" in systemd, systemd
    assert "nano" not in systemd, systemd
    assert "PATH=/usr/bin:/a:/b\n" in systemd, systemd
    ldso = (root / "etc/ld.so.conf").read_text()
    assert "/opt/l1\n" in ldso, ldso
    assert "/opt/l2" not in ldso, ldso

    rc, out = _emerge(emerge_binary, env, "--unmerge", f"={CATEGORY}/p1327e-1")
    assert rc == 0, out
    assert not _installed(root, "p1327e-1"), out
    assert "export EDITOR" not in (root / "etc/profile.env").read_text()
    assert "PATH" not in (root / "etc/profile.env").read_text()
    assert "EDITOR" not in (root / "etc/csh.env").read_text()
    assert "EDITOR" not in (
        root / "etc/environment.d/10-gentoo-env.conf"
    ).read_text()
    assert "/opt/l1" not in (root / "etc/ld.so.conf").read_text()


def test_unmerge_of_a_package_without_env_d_keeps_the_generated_files(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path, emerge_binary, with_plain=True)
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1327g-1")
    assert rc == 0, out
    before = {path: (root / path).read_bytes() for path in ENV_FILES}
    rc, out = _emerge(emerge_binary, env, "--unmerge", f"={CATEGORY}/p1327g-1")
    assert rc == 0, out
    assert not _installed(root, "p1327g-1"), out
    assert "export EDITOR='nano'" in (root / "etc/profile.env").read_text()
    for path, data in before.items():
        assert (root / path).read_bytes() == data, path
