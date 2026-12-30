"""Backlog #1481: a log directory portuale creates is closed to other users.

Expected values:
- Portage 3rdparty `lib/portage/package/ebuild/prepare_build_dirs.py`,
  `prepare_build_dirs`, and `lib/portage/elog/mod_save.py`, `process`: a
  missing `PORTAGE_LOGDIR` is made 02770, group `portage`, and a directory
  that exists keeps its permissions.
- `prepare_build_dirs.py`, `_ensure_log_subdirs`: its subdirectories take the
  set-group-ID and group bits of the log directory.
- Probe of `mod_save.process` under umask 022 on 2026-12-29: the log
  directory is 02770 and `elog` below it 02775.

Temporary roots and a generated repository. The oracle is the mode and group
of the directories after a merge.
"""

import grp
import hashlib
import os
import stat
from pathlib import Path

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

NAME = "p1481"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    text = (
        'EAPI=8\nDESCRIPTION="p1481"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        'pkg_postinst() { elog "a line to keep"; }\n'
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / PF).write_text(
        "DEFINED_PHASES=postinst\nDESCRIPTION=p1481\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)
    logdir = tmp_path / "logs"
    env["PORTUALE_LOGDIR"] = str(logdir)
    env["PORTAGE_ELOG_SYSTEM"] = "save"
    return env, logdir


def _merge(emerge_binary, env):
    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    return out


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_a_new_log_directory_is_closed(emerge_binary, tmp_path):
    env, logdir = _setup(tmp_path)
    try:
        gid = grp.getgrnam("portage").gr_gid
    except KeyError:
        pytest.skip("no portage group")
    if os.geteuid() != 0 and gid not in os.getgroups():
        pytest.skip("not in the portage group")
    env["PORTAGE_GRPNAME"] = "portage"
    # The repos filter's user namespace shows the caller's own group as
    # `portage`, so the group on disk can only be read without it.
    env["PMTEST_REPOS_FILTER"] = "off"
    # The bypass shows the host repos.conf again, so pin the repo set.
    conf = Path(env["PORTAGE_CONFIGROOT"]) / "etc/portage/repos.conf"
    env["PORTAGE_REPOSITORIES"] = conf.read_text()
    out = _merge(emerge_binary, env)
    assert "Global Updates" not in out, out
    assert _mode(logdir) == 0o2770, out
    assert _mode(logdir / "elog") == 0o2775, out
    assert logdir.stat().st_gid == gid, out
    assert (logdir / "elog").stat().st_gid == gid, out
    assert list((logdir / "elog").iterdir()), out


def test_without_the_group_the_directory_is_the_owners_alone(emerge_binary, tmp_path):
    """The merge still works, and no other group gets the directory."""
    env, logdir = _setup(tmp_path)
    env["PORTAGE_GRPNAME"] = "no-such-group-p1481"
    out = _merge(emerge_binary, env)
    assert _mode(logdir) == 0o2700, out
    assert list((logdir / "elog").iterdir()), out


def test_an_existing_log_directory_keeps_its_mode(emerge_binary, tmp_path):
    env, logdir = _setup(tmp_path)
    logdir.mkdir()
    logdir.chmod(0o755)
    group = logdir.stat().st_gid
    out = _merge(emerge_binary, env)
    assert _mode(logdir) == 0o755, out
    assert logdir.stat().st_gid == group, out
