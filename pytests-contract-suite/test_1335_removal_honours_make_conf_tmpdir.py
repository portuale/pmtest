"""Backlog #1335: removal ignores `PORTAGE_TMPDIR` from `make.conf`.

Portage 327efffc9 (the atlas's pinned tree), scenario `g20_unmergetmp`
(2026-12-24): removal phases run under the `PORTAGE_TMPDIR` from
`make.conf`. The atlas recorded Portage's `pkg_prerm` `${T}` under the
configured temporary directory and portuale's under `/var/tmp/portage`.

The opposite keeps the existing precedence: calling-environment
`PORTAGE_TMPDIR` stays the highest config layer over `make.conf`.

Temporary roots and a generated repository. The oracle is the removal
hook's recorded `${T}` path and the installed database.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

PKG = f"{CATEGORY}/p1335"


def _write_ebuild(repo, name, version):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
        'pkg_prerm() { echo "T=${T}" > "${EROOT}/prerm-ran"; }\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install prerm\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _make_env(tmp_path):
    root, env = _scenario(tmp_path)
    _write_ebuild(tmp_path / "repo", "p1335", "1")
    write_repo_categories(tmp_path / "repo")
    return root, env


def test_removal_uses_portage_tmpdir_from_make_conf(tmp_path, emerge_binary):
    root, env = _make_env(tmp_path)
    env.pop("PORTAGE_TMPDIR", None)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    t_path = (root / "prerm-ran").read_text()
    assert str(tmp_path / "pt") in t_path, t_path
    assert "/var/tmp/portage" not in t_path, t_path
    assert not _installed(root, "p1335-1"), out


def test_calling_env_portage_tmpdir_still_wins_over_make_conf(tmp_path, emerge_binary):
    """Opposite: the calling environment stays higher than `make.conf`."""
    root, env = _make_env(tmp_path)
    env_tmp = tmp_path / "envpt"
    env_tmp.mkdir()
    env["PORTAGE_TMPDIR"] = str(env_tmp)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    t_path = (root / "prerm-ran").read_text()
    assert str(env_tmp) in t_path, t_path
    assert str(tmp_path / "pt") not in t_path, t_path
    assert not _installed(root, "p1335-1"), out
