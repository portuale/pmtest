"""Backlog #1395: the installed copy of a private ebuild is still readable.

Expected values:
- Portage 327efffc9 `lib/portage/dbapi/vartree.py`, `dblink.copyfile`, copies
  each `build-info` file with `shutil.copyfile` (content only; the
  destination takes its mode from the process umask). Portage resets its
  process umask to `0o22` at startup (`lib/portage/_legacy_globals.py`,
  "Portage needs to ensure a sane umask for the files it creates"), so the
  database copy at `/var/db/pkg/<cat>/<pf>/<pf>.ebuild` is `0644` whatever
  the caller's umask and whatever mode the source ebuild had.
- The atlas scenario `g23_env` (row 190, caller umask 077, Portage
  327efffc9, run 2026-12-25) records Portage's
  `/var/db/pkg/dev-libs/a-1/a-1.ebuild` as `file 0o644` while Portuale's is
  `file 0o600`.

Temporary roots and a generated repository. The oracle is the installed
ebuild file's mode and content.
"""

import hashlib
import os
import stat
import subprocess

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _scenario

NAME = "p1395"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"

EBUILD_TEXT = (
    'EAPI=8\nDESCRIPTION="p1395"\nSLOT="0"\nKEYWORDS="amd64"\n'
    'S="${WORKDIR}"\n'
    "src_install() {\n"
    "\tdodir /usr/share/${PN}\n"
    '\techo installed > "${ED}/usr/share/${PN}/ok" || die\n'
    "}\n"
)


def _write_ebuild(repo, mode):
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    ebuild = pkg_dir / f"{PF}.ebuild"
    ebuild.write_text(EBUILD_TEXT)
    os.chmod(ebuild, mode)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / PF).write_text(
        "DEFINED_PHASES=install\nDESCRIPTION=p1395\nEAPI=8\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(EBUILD_TEXT.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)


def _emerge(emerge_binary, env, umask, *args):
    result = subprocess.run(
        [
            "sh",
            "-c",
            f'umask {umask}; exec "$@"',
            "sh",
            str(emerge_binary),
            "--color=n",
            *args,
            "--oneshot",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return result.returncode, result.stdout + result.stderr


@pytest.mark.parametrize("umask", ["077", "022"])
def test_private_source_ebuild_installs_a_readable_database_copy(
    emerge_binary, tmp_path, umask
):
    root, env = _scenario(tmp_path)
    _write_ebuild(tmp_path / "repo", 0o600)
    rc, out = _emerge(emerge_binary, env, umask, ATOM)
    assert rc == 0, out
    installed = root / "var/db/pkg" / CATEGORY / PF / f"{PF}.ebuild"
    assert installed.read_text() == EBUILD_TEXT
    mode = stat.S_IMODE(installed.stat().st_mode)
    assert mode == 0o644, f"installed ebuild mode {oct(mode)}"


def test_world_readable_source_ebuild_copy_stays_readable(emerge_binary, tmp_path):
    """Opposite: an ordinary 0644 repository ebuild installs the same 0644
    database copy under the normal umask."""
    root, env = _scenario(tmp_path)
    _write_ebuild(tmp_path / "repo", 0o644)
    rc, out = _emerge(emerge_binary, env, "022", ATOM)
    assert rc == 0, out
    installed = root / "var/db/pkg" / CATEGORY / PF / f"{PF}.ebuild"
    assert installed.read_text() == EBUILD_TEXT
    mode = stat.S_IMODE(installed.stat().st_mode)
    assert mode == 0o644, f"installed ebuild mode {oct(mode)}"
