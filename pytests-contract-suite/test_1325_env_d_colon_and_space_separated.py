"""Backlog #1325: env.d declares COLON_SEPARATED and SPACE_SEPARATED keys.

A file declaring `COLON_SEPARATED="XDG_DATA_DIRS"` must make that variable
cumulative across env.d files, and likewise for `SPACE_SEPARATED`; the
declaration keys themselves are not environment variables. Portage 3.0.84
collates both sets after reading every file (`lib/portage/util/env_update.py`,
`_env_update`), so a declaration in any file applies to all files.

The oracle is the generated `/etc/profile.env` and systemd environment file
after a real merge into a temporary root; the control test is the default
cumulative set and a scalar, which must not change.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

ENV_PKG = "p1325env"


def envd_ebuild(repo, name, files):
    """One ebuild installing `files` as `/etc/env.d/<name>`, with md5-cache."""
    pf = f"{name}-1"
    lines = [
        "EAPI=8",
        f'DESCRIPTION="{pf}"',
        'SLOT="0"',
        'KEYWORDS="amd64"',
        'S="${WORKDIR}"',
        "src_install() {",
        '\tmkdir -p "${ED}/etc/env.d"',
    ]
    for fname, text in files.items():
        lines.append(f"\tcat > \"${{ED}}/etc/env.d/{fname}\" <<'EOF'")
        lines.append(text.rstrip("\n"))
        lines.append("EOF")
    lines.append("}")
    body = "\n".join(lines) + "\n"
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(body)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(body.encode()).hexdigest()}\n"
    )


def merge_envd(emerge_binary, tmp_path, files, name=ENV_PKG):
    root, env = _scenario(tmp_path)
    envd_ebuild(tmp_path / "repo", name, files)
    write_repo_categories(tmp_path / "repo")
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/{name}-1")
    assert rc == 0, out
    return root, out


def test_declared_colon_and_space_keys_accumulate_across_files(emerge_binary, tmp_path):
    root, out = merge_envd(
        emerge_binary,
        tmp_path,
        {
            "00a": 'COLON_SEPARATED="XDG_DATA_DIRS"\nXDG_DATA_DIRS="/usr/share"\n'
            'SPACE_SEPARATED="FOOFLAGS"\nFOOFLAGS="a"\n',
            "50b": 'XDG_DATA_DIRS="/opt/share"\nFOOFLAGS="b"\n',
        },
    )
    profile = (root / "etc/profile.env").read_text()
    assert "export XDG_DATA_DIRS='/usr/share:/opt/share'" in profile, profile
    assert "export FOOFLAGS='a b'" in profile, profile
    assert "COLON_SEPARATED" not in profile, profile
    assert "SPACE_SEPARATED" not in profile, profile
    systemd = (root / "etc/environment.d/10-gentoo-env.conf").read_text()
    assert "XDG_DATA_DIRS=/usr/share:/opt/share" in systemd, systemd
    assert "FOOFLAGS=a b" in systemd, systemd


def test_default_cumulative_keys_stack_and_scalars_take_the_last_file(emerge_binary, tmp_path):
    root, _ = merge_envd(
        emerge_binary,
        tmp_path,
        {
            "10a": 'PATH="/usr/bin:/a"\nCONFIG_PROTECT="/opt/x /opt/y"\nEDITOR=vi\n',
            "20b": 'PATH="/a:/b"\nCONFIG_PROTECT="/opt/y /opt/z"\nEDITOR=nano\n',
        },
    )
    profile = (root / "etc/profile.env").read_text()
    assert "export PATH='/usr/bin:/a:/b'" in profile, profile
    assert "export CONFIG_PROTECT='/opt/x /opt/y /opt/z'" in profile, profile
    assert "export EDITOR='nano'" in profile, profile
