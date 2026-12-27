"""Backlog #1398: without --keep-going, running builds finish and are merged.

Portage 3.0.84's Scheduler keeps running tasks after a failure without
--keep-going: `_keep_scheduling` (`lib/_emerge/Scheduler.py:2201`) only stops
new work, while `_terminate_tasks` is reached from the `terminate()` signal
path (`PollScheduler.py:106`), not from a package failure.  A build that was
already running completes and its merge lands.  The atlas fixture
`g26_keepgoing` (`jobs_stop_slow`) shows the same: `a` and `z` are installed
after `bad` fails.  A package waiting for one of them must not start.

Temporary roots and a generated repository.  The oracle is the installed
database, the merged files, the exit status and the output.
"""

import hashlib
import os

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

GOOD = f"{CATEGORY}/p1398good"
BAD = f"{CATEGORY}/p1398bad"
LATER = f"{CATEGORY}/p1398later"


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


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1398good", body="src_compile() { sleep 3; }\n")
    _ebuild(repo, "p1398bad", body="src_compile() { die boom; }\n")
    _ebuild(repo, "p1398later", rdepend="dev-libs/p1398good")
    write_repo_categories(repo)
    return root, env


def test_failed_build_lets_running_builds_finish_and_stops_new_ones(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--jobs=2", GOOD, BAD, LATER)
    assert rc == 1, out
    assert "Failed to emerge dev-libs/p1398bad-1" in out, out
    assert _installed(root, "p1398good-1"), out
    assert (root / "usr/share/p1398good/x").exists(), out
    assert not _installed(root, "p1398bad-1"), out
    assert not _installed(root, "p1398later-1"), out
    assert "the merge list cannot proceed" not in out, out


def test_keep_going_still_builds_what_a_failed_build_did_not_need(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--jobs=2", "--keep-going", GOOD, BAD, LATER)
    assert rc == 1, out
    assert _installed(root, "p1398good-1"), out
    assert not _installed(root, "p1398bad-1"), out
    assert _installed(root, "p1398later-1"), out


def test_a_running_build_that_lands_after_a_failure_removes_what_it_blocks(
    emerge_binary, tmp_path
):
    """The blocker owner must not stay installed beside the package it blocks."""
    root, env = _setup(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1398old")
    _ebuild(
        repo,
        "p1398owner",
        body="src_compile() { sleep 3; }\n",
        rdepend="!dev-libs/p1398old",
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"{CATEGORY}/p1398old")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--jobs=2", f"{CATEGORY}/p1398owner", BAD)
    assert rc == 1, out
    assert "Failed to emerge dev-libs/p1398bad-1" in out, out
    assert _installed(root, "p1398owner-1"), out
    assert not _installed(root, "p1398old-1"), out
