"""Backlog #1379: `FEATURES=test-fail-continue` does not stop the build on a failing test.

Expected values:
- Portage's `lib/_emerge/EbuildPhase.py` `_ebuild_exit_unlocked` (:417-426):
  a failed `test` phase with `test-fail-continue` in `FEATURES` creates the
  `${PORTAGE_BUILDDIR}/.tested` marker and counts as success, so `src_install`
  and the merge run; the failure is still reported. Without the feature the
  phase fails the build.
- The atlas scenario `g23_test` (runs 6 and 7) with Portage 327efffc9 on
  2026-12-25: the failing `src_test` stops the plain `FEATURES=test` run
  (rc 1, no install), while `FEATURES="test test-fail-continue"` exits 0 and
  runs `src_install`.

Temporary roots and a generated repository. The oracle is the exit status,
the phase output and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)

NAME = "p1379a"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"


def _add_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'IUSE="test"\nS="${WORKDIR}"\n'
        'src_test() { die "test broke"; }\n'
        'src_install() {\n'
        '\techo "@@ install ran"\n'
        '\tinsinto /usr/share/${PN}\n'
        '\techo ok > x\n'
        '\tdoins x\n'
        '}\n'
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / PF).write_text(
        "DEFINED_PHASES=install test\n"
        f"DESCRIPTION={PF}\nEAPI=8\nIUSE=test\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path, features):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _add_ebuild(repo)
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text().replace('FEATURES="', f'FEATURES="{features} ', 1))
    return root, env


def test_failing_test_with_test_fail_continue_still_installs(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path, "test test-fail-continue")
    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    assert "test broke" in out, out
    assert "@@ install ran" in out, out
    assert (root / "var/db/pkg" / CATEGORY / PF).is_dir(), out
    assert (root / "usr/share" / NAME / "x").read_text() == "ok\n", out


@pytest.mark.parametrize("shell", ["bash", "brush"])
def test_failing_test_still_works_with_both_shells(emerge_binary, tmp_path, shell):
    root, env = _setup(tmp_path, "test test-fail-continue")
    rc, out = _emerge(emerge_binary, env, "--shell", shell, "--oneshot", ATOM)
    assert rc == 0, out
    assert "@@ install ran" in out, out
    assert (root / "var/db/pkg" / CATEGORY / PF).is_dir(), out


def test_failing_test_without_test_fail_continue_stops_the_build(
    emerge_binary, tmp_path
):
    """Opposite: without `test-fail-continue` the failing test still fails."""
    root, env = _setup(tmp_path, "test")
    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 1, out
    assert "test broke" in out, out
    assert "@@ install ran" not in out, out
    assert not (root / "var/db/pkg" / CATEGORY / PF).exists(), out
