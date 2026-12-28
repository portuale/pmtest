"""Backlog #1471: what a merge writes is readable by other users, whatever the
caller's umask.

Expected values:
- Portage 327efffc9 sets `os.umask(0o22)` at startup (`lib/_emerge/main.py`,
  `emerge_main`; `lib/portage/_legacy_globals.py`), so every file and
  directory it newly creates gets the usual 0644 / 0755.
- Charter, a healthy installation: an installed-package database or an
  `/etc/profile.env` that only root can read breaks the other users.
- The atlas scenario `g23_env` (run 4, caller umask 077, Portage 327efffc9,
  run 2026-12-28) records the difference.

Temporary roots and a generated repository; the remote case uses an `ssh`
stand-in whose shell has umask 077, like a client with a strict root umask.
The oracle is the mode of each path the run created.
"""

import os
import stat
import subprocess
from pathlib import Path

from test_1073_uninstall_rows_are_executed import CATEGORY, _scenario
from test_1131_remote_applies_package_moves import NEW_ENTRY, _moved_client
from test_portuale import FIXTURES_ROOT

PF = "p1073qt-1"
ATOM = f"={CATEGORY}/{PF}"


def _under_umask_077(argv, env):
    run = subprocess.run(
        ["sh", "-c", 'umask 077; exec "$@"', "sh", *map(str, argv)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def _modes(root, paths):
    return {p: oct(stat.S_IMODE((root / p).lstat().st_mode)) for p in paths}


def test_a_merge_leaves_the_database_and_etc_readable(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    (root / "var/lib/portage/world").unlink()
    (root / "var/lib/portage").rmdir()
    (root / "var/lib").rmdir()
    (root / "var").rmdir()
    assert not (root / "etc").exists()
    rc, out = _under_umask_077([emerge_binary, "--color=n", ATOM], env)
    assert rc == 0, out
    entry = f"var/db/pkg/{CATEGORY}/{PF}"
    dirs = [
        "var",
        "var/db",
        "var/db/pkg",
        f"var/db/pkg/{CATEGORY}",
        entry,
        "var/lib/portage",
        "etc",
    ]
    files = [
        f"{entry}/CONTENTS",
        f"{entry}/COUNTER",
        f"{entry}/metadata",
        "var/lib/portage/world",
        "etc/profile.env",
        "etc/csh.env",
        "etc/ld.so.conf",
    ]
    expected = {**{d: "0o755" for d in dirs}, **{f: "0o644" for f in files}}
    assert _modes(root, expected) == expected, out


SSH_STAND_IN = """#!/bin/sh
while [ $# -gt 0 ]; do
    case "$1" in
        -p|-i|-o|-l) shift 2 ;;
        *) break ;;
    esac
done
shift
umask 077
exec sh -c "$*"
"""


def test_a_remote_merge_does_not_depend_on_the_client_umask(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text(SSH_STAND_IN)
    (bin_dir / "ssh").chmod(0o755)
    env = dict(fixture_env)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        HOME=str(tmp_path),
        ROOT=str(server),
        PORTAGE_RUNNING_ROOT=str(server),
        PORTAGE_OVERRIDE_EPREFIX=str(server),
        PORTAGE_CONFIGROOT=str(cfg),
    )
    binpkg = Path(FIXTURES_ROOT) / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"
    rc, out = _under_umask_077(
        [
            mrg_binary, "--getbinpkgonly",
            "--remote-hostname", "stand-in",
            "--remote-transport", "ssh",
            "--remote-root", client,
            "--remote-workdir", tmp_path / "work",
            "--remote-etc-portage", f"server:{cfg}",
            "--remote-binpkg", binpkg,
        ],
        env,
    )
    assert rc == 0, out
    new_entry = client / NEW_ENTRY
    merged = [p for p in (client / "var/db/pkg").glob("*/binpkgrmpkg-*")]
    assert new_entry.is_dir() and merged, out
    private = [
        str(p.relative_to(client))
        for top in merged
        for p in [top, *top.iterdir()]
        if not p.stat().st_mode & stat.S_IROTH
    ]
    assert private == [], out
