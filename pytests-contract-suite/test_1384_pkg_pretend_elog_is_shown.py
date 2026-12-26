"""Backlog #1384: `pkg_pretend` elog messages are kept and shown at the end.

Portage 327efffc9 `_emerge/Scheduler.py::_run_pkg_pretend_one` calls
`portage.elog.elog_process(x.cpv, settings)` in its `finally` block after
running the pretend phase, before the clean, so the `pkg_pretend` `elog`
lines reach the elog modules and the end-of-run `Messages for package`
block. The atlas scenario `g23_log` (run 0, 2026-12-26) shows Portage
printing `@@ e-pretend` in a `Messages for package` block where portuale
prints none.

The opposite is the existing class filter: a `pkg_pretend` `elog` line
(LOG class) stays out when `PORTAGE_ELOG_CLASSES` asks for `warn` only.

Temporary roots and a generated repository. The oracle is the exit status,
the end-of-run summary block and the saved summary log.
"""

import hashlib
import subprocess

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

NAME = "p1384log"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"


def _write_ebuild(repo, name, version, body):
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
    defined = "pretend install" if "pkg_pretend" in body else "install"
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={defined}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    body = (
        'pkg_pretend() { elog "pretend elog line"; }\n'
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo x > "${ED}/usr/share/${PN}/v" || die\n'
        "}"
    )
    _write_ebuild(repo, NAME, "1", body)
    write_repo_categories(repo)
    return root, env


def _summary_block(out):
    at = out.find("Messages for package")
    return out[at:] if at >= 0 else ""


def test_pkg_pretend_elog_message_reaches_the_summary(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    result = subprocess.run(
        [str(emerge_binary), "--color=n", ATOM],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout + result.stderr
    block = _summary_block(out)
    assert f"Messages for package {CATEGORY}/{PF}" in block, out
    assert "pretend elog line" in block, out
    summary = root / "var/log/portuale/elog/summary.log"
    assert summary.is_file(), out
    assert "pretend elog line" in summary.read_text(), summary.read_text()


def test_pkg_pretend_elog_message_is_still_class_filtered(emerge_binary, tmp_path):
    """Opposite: a LOG-class pretend message is dropped when classes exclude it."""
    _, env = _setup(tmp_path)
    env["PORTAGE_ELOG_CLASSES"] = "warn"
    result = subprocess.run(
        [str(emerge_binary), "--color=n", ATOM],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    block = _summary_block(result.stdout + result.stderr)
    assert "pretend elog line" not in block, block
