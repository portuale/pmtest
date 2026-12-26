"""Backlog #1341: `ebuild <file> unmerge` stops halfway on a failed hook.

Portage 327efffc9 (the atlas's pinned tree), scenario `g18_cmd`
(2026-12-24): `dblink.unmerge` (`lib/portage/dbapi/vartree.py`) runs
`pkg_prerm`, removes the package's files and runs `pkg_postrm` even when
one hook dies. It reports the failure (`!!! FAILED prerm: <code>` /
`!!! FAILED postrm: <code>`), finishes the removal, drops the VDB entry
and returns 0. The atlas recorded Portage's files and VDB entry gone with
rc 0 while portuale stopped with rc 1.

The opposite keeps normal removal unchanged: a healthy package removes
its files and VDB entry with rc 0 and no failure report.

Temporary roots and a generated repository. The oracle is the exit status,
the failure report words, the live files and the installed database.
"""

import hashlib
import subprocess

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

PKG = f"{CATEGORY}/p1341"


def _write_ebuild(repo, name, version, hook):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
        f"{hook}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    defined = "install" + (" prerm" if "pkg_prerm" in hook else "")
    defined += " postrm" if "pkg_postrm" in hook else ""
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={defined}\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _make_env(tmp_path, hook):
    root, env = _scenario(tmp_path)
    _write_ebuild(tmp_path / "repo", "p1341", "1", hook)
    write_repo_categories(tmp_path / "repo")
    ebuild = tmp_path / "repo" / CATEGORY / "p1341" / "p1341-1.ebuild"
    return root, env, ebuild


def _ebuild_unmerge(ebuild_binary, env, ebuild):
    run = subprocess.run(
        [str(ebuild_binary), str(ebuild), "unmerge"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


@pytest.mark.parametrize("phase", ["prerm", "postrm"])
def test_ebuild_unmerge_finishes_after_a_failing_hook(
    tmp_path, emerge_binary, ebuild_binary, phase
):
    root, env, ebuild = _make_env(tmp_path, f"pkg_{phase}() {{ die boom; }}")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out

    rc, out = _ebuild_unmerge(ebuild_binary, env, ebuild)
    assert rc == 0, out
    assert f"FAILED {phase}: 1" in out, out
    assert not (root / "usr/share/p1341/v").exists(), out
    assert not _installed(root, "p1341-1"), out


def test_healthy_ebuild_unmerge_still_reports_no_failure(
    tmp_path, emerge_binary, ebuild_binary
):
    """Opposite: a healthy package removes cleanly with no failure report."""
    root, env, ebuild = _make_env(tmp_path, "")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out

    rc, out = _ebuild_unmerge(ebuild_binary, env, ebuild)
    assert rc == 0, out
    assert "FAILED" not in out, out
    assert not (root / "usr/share/p1341/v").exists(), out
    assert not _installed(root, "p1341-1"), out
