"""Backlog #1189: under --jobs a failed removal stops new builds and is in the summary.

Portage 3.0.84 schedules an uninstall task as soon as its blocker owner has
merged (`lib/_emerge/Scheduler.py:2098`, `_choose_pkg` prefers uninstall
operations) and records a failed task in `_failed_pkgs` (`_do_merge_exit`,
`:1796`).  Without --keep-going `_keep_scheduling` (`:2201`) then starts no
new build, while builds already running finish.  The failed removal is listed
by the end-of-run summary (`:1656`) with the `installed in '<root>/' scheduled
for uninstall` label from `Package.__str__` (`Package.py:644`).

The removal is made to fail by taking the write permission off the installed
VDB entry, as in test_1181.  `slow` keeps one build slot busy while the blocker
owner (`app`) merges and the uninstall of `old` runs; `later` depends on both
`app` and `slow`, so it is not yet dispatchable then.

Temporary roots and a generated repository.  The oracle is the installed
database, the exit status and the output.
"""

import hashlib
import os

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

APP = f"{CATEGORY}/p1189app"
OLD = f"{CATEGORY}/p1189old"
SLOW = f"{CATEGORY}/p1189slow"
LATER = f"{CATEGORY}/p1189later"

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores the missing write permission"
)


def _ebuild(repo, name, version="1", body="", rdepend=""):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\nS="${{WORKDIR}}"\n'
        + body
        + "src_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/x || die\n}\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=compile install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1189app", rdepend="!dev-libs/p1189old")
    _ebuild(repo, "p1189old")
    _ebuild(repo, "p1189slow", body="src_compile() { sleep 3; }\n")
    _ebuild(repo, "p1189later", rdepend="dev-libs/p1189app dev-libs/p1189slow")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={OLD}-1")
    assert rc == 0, out
    return root, env


def _run_with_failed_removal(emerge_binary, tmp_path, *flags):
    root, env = _setup(emerge_binary, tmp_path)
    entry = root / "var/db/pkg" / CATEGORY / "p1189old-1"
    entry.chmod(0o555)
    try:
        return root, _emerge(emerge_binary, env, "--jobs=2", *flags, APP, SLOW, LATER)
    finally:
        entry.chmod(0o755)


def test_failed_removal_stops_new_builds(emerge_binary, tmp_path):
    root, (rc, out) = _run_with_failed_removal(emerge_binary, tmp_path)
    assert rc == 1, out
    assert "Failed to unmerge dev-libs/p1189old-1" in out, out
    assert _installed(root, "p1189old-1"), out
    assert _installed(root, "p1189app-1"), out
    assert _installed(root, "p1189slow-1"), out
    assert not _installed(root, "p1189later-1"), out


def test_failed_removal_is_in_the_failure_summary(emerge_binary, tmp_path):
    root, (rc, out) = _run_with_failed_removal(
        emerge_binary, tmp_path, "--keep-going"
    )
    assert rc == 1, out
    assert "The following package has failed to build, install, or execute postinst:" in out, out
    assert "p1189old-1" in out and "scheduled for uninstall" in out, out
    assert _installed(root, "p1189old-1"), out
    assert _installed(root, "p1189later-1"), out


def test_successful_removal_under_jobs_is_unchanged(emerge_binary, tmp_path):
    root, env = _setup(emerge_binary, tmp_path)
    rc, out = _emerge(emerge_binary, env, "--jobs=2", APP, SLOW, LATER)
    assert rc == 0, out
    assert not _installed(root, "p1189old-1"), out
    for pf in ("p1189app-1", "p1189slow-1", "p1189later-1"):
        assert _installed(root, pf), out
    assert "failed to build, install, or execute postinst" not in out, out
