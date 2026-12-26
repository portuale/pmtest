"""Backlog #1151: `ebuild <file> unmerge` runs the elog modules on rm messages.

Portage 327efffc9 `lib/portage/dbapi/vartree.py::dblink.unmerge` calls
`self._elog_process(phasefilter=("prerm", "postrm"))`, handing the removal
hooks' `elog`/`ewarn` lines to the configured modules; portuale's
`ebuild_unmerge::run_unmerge` ran both hooks but never called elog. The
expected behaviour is property 5 of the charter (messages reach the user)
and Portage's module dispatch.

The opposite is a package whose hooks log nothing: no `Messages for package`
block appears.

Temporary roots and a generated repository. The oracle is the exit status,
the `Messages for package` block and the removed package.
"""

import hashlib
import subprocess

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario


def _write_ebuild(repo, name, version, hooks):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        f"{hooks}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo x > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    defined = "install" + (" prerm" if "pkg_prerm" in hooks else "")
    defined += " postrm" if "pkg_postrm" in hooks else ""
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={defined}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(
        repo,
        "p1151log",
        "1",
        'pkg_prerm() { ewarn "prerm elog line"; }\n'
        'pkg_postrm() { elog "postrm elog line"; }',
    )
    _write_ebuild(repo, "p1151quiet", "1", "")
    write_repo_categories(repo)
    return root, env, repo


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


def test_ebuild_unmerge_processes_prerm_postrm_elog(
    emerge_binary, ebuild_binary, tmp_path
):
    root, env, repo = _setup(tmp_path)
    pf = "p1151log-1"
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/{pf}")
    assert rc == 0, out
    ebuild = repo / CATEGORY / "p1151log" / f"{pf}.ebuild"
    rc, out = _ebuild_unmerge(ebuild_binary, env, ebuild)
    assert rc == 0, out
    marker = f"Messages for package {CATEGORY}/{pf}"
    assert marker in out, out
    block = out[out.index(marker):]
    assert "prerm elog line" in block, out
    assert "postrm elog line" in block, out
    assert not (root / "var/db/pkg" / CATEGORY / pf).exists(), out


def test_ebuild_unmerge_quiet_hooks_print_no_block(
    emerge_binary, ebuild_binary, tmp_path
):
    """Opposite: no messages from the hooks means no Messages block."""
    root, env, repo = _setup(tmp_path)
    pf = "p1151quiet-1"
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/{pf}")
    assert rc == 0, out
    ebuild = repo / CATEGORY / "p1151quiet" / f"{pf}.ebuild"
    rc, out = _ebuild_unmerge(ebuild_binary, env, ebuild)
    assert rc == 0, out
    assert "Messages for package" not in out, out
    assert not (root / "var/db/pkg" / CATEGORY / pf).exists(), out
