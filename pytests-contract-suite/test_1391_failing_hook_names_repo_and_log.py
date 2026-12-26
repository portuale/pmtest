"""Backlog #1391: a failing `prerm`/`postrm` or `pkg_config` names its repo and log.

Portage 327efffc9 `doebuild.py::doebuild_environment` puts the package's
repository (`PORTAGE_REPO_NAME`) and log path (`PORTAGE_LOG_FILE`) in the
phase environment, so `bin/isolated-functions.sh::die` reports
`ERROR: dev-libs/a-1::test failed (prerm phase):` and the
`The complete build log is located at '...'` line. Portuale's vdb-saved-env
hook path left both unset, producing `dev-libs/a-1:: failed (...)` with no
log line. Atlas scenarios `g24_hooks` (run 5, `emerge =dev-libs/a-2`) and
`g25_ask` (run 20, `emerge --config dev-libs/bad`) recorded the broken
shapes on 2026-12-26.

The opposite is a healthy hook: it succeeds and reports no failed phase.

Temporary roots and a generated repository. The oracle is the exit status,
the phase failure text and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

REPO = "t1073"


def _write_ebuild(repo, name, version, body, defined):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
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


def _install_body(extra=""):
    return (
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo x > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
        f"{extra}"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for phase in ("prerm", "postrm"):
        _write_ebuild(
            repo,
            f"p1391{phase}",
            "1",
            _install_body(f'pkg_{phase}() {{ die "boom {phase}"; }}'),
            f"install {phase}",
        )
    _write_ebuild(
        repo,
        "p1391cfg",
        "1",
        _install_body('pkg_config() { die "boom config"; }'),
        "install config",
    )
    _write_ebuild(
        repo,
        "p1391ok",
        "1",
        _install_body(
            'pkg_prerm() { :; }\npkg_postrm() { :; }\npkg_config() { :; }'
        ),
        "install prerm postrm config",
    )
    write_repo_categories(repo)
    return root, env, repo


@pytest.mark.parametrize("phase", ["prerm", "postrm"])
def test_failing_unmerge_hook_names_repo_and_log(emerge_binary, tmp_path, phase):
    root, env, repo = _setup(tmp_path)
    name = f"p1391{phase}"
    pf = f"{name}-1"
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/{pf}")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--unmerge", f"={CATEGORY}/{pf}")
    assert rc == 0, out
    assert f"{CATEGORY}/{pf}::{REPO} failed ({phase} phase)" in out, out
    assert f"{CATEGORY}/{pf}:: failed" not in out, out
    assert f"The complete build log is located at '" in out, out
    assert f"{pf}/temp/build.log" in out, out
    assert not (root / "var/db/pkg" / CATEGORY / pf).exists(), out


def test_failing_pkg_config_names_repo_and_log(emerge_binary, tmp_path):
    root, env, _ = _setup(tmp_path)
    pf = "p1391cfg-1"
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/{pf}")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--config", f"={CATEGORY}/{pf}")
    assert rc != 0, out
    assert f"{CATEGORY}/{pf}::{REPO} failed (config phase)" in out, out
    assert f"{CATEGORY}/{pf}:: failed" not in out, out
    assert f"{CATEGORY}/{pf}::'" not in out, out
    assert "The complete build log is located at '" in out, out
    assert f"{pf}/temp/build.log" in out, out


def test_healthy_hooks_report_no_failure(emerge_binary, tmp_path):
    """Opposite: healthy removal and config hooks succeed without failure text."""
    root, env, _ = _setup(tmp_path)
    pf = "p1391ok-1"
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/{pf}")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--config", f"={CATEGORY}/{pf}")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--unmerge", f"={CATEGORY}/{pf}")
    assert rc == 0, out
    assert "failed (prerm phase)" not in out, out
    assert "failed (postrm phase)" not in out, out
    assert "failed (config phase)" not in out, out
    assert not (root / "var/db/pkg" / CATEGORY / pf).exists(), out
