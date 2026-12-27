"""Backlog #1399: `emerge --config --pretend` is refused and changes nothing.

Portage 327efffc9 `_emerge/actions.py` (`run_action`) refuses `--pretend` for
the `config`, `metadata`, `regen` and `sync` actions:
`emerge: The 'config' action does not support '--pretend'.` on stderr, exit 1.
The atlas scenario `g25_config` (run 2026-12-25) recorded Portage refusing
while Portuale ran `pkg_config` and created `<ROOT>/configured`; Portuale's
code comment claimed Portage ignores `--pretend` for `--config`.

The opposite is the same package configured without `--pretend`: `pkg_config`
runs and writes the file.

Temporary roots and a generated repository. The oracle is the exit status,
the refusal message and the absence of `<ROOT>/configured`.
"""

import hashlib

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario
from conftest import write_repo_categories

PKG = f"{CATEGORY}/p1399cfg"


def _write_ebuild(repo, name, version, body, defined):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo x > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
        f"{body}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={defined}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(
        repo,
        "p1399cfg",
        "1",
        'pkg_config() { echo ran >> "${EROOT}/configured"; }',
        "install config",
    )
    write_repo_categories(repo)
    return root, env, repo


def test_config_pretend_is_refused_without_side_effects(emerge_binary, tmp_path):
    root, env, _repo = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--config", "--pretend", PKG)
    assert rc == 1, out
    assert "emerge: The 'config' action does not support '--pretend'." in out, out
    assert "Configuring pkg..." not in out, out
    assert not (root / "configured").exists(), out


def test_config_without_pretend_runs_pkg_config(emerge_binary, tmp_path):
    """Opposite: a real `--config` still runs `pkg_config` and writes the file."""
    root, env, _repo = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, f"={PKG}-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--config", PKG)
    assert rc == 0, out
    assert "Configuring pkg..." in out, out
    assert (root / "configured").read_text() == "ran\n", out
