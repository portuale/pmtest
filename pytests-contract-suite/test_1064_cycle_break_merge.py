"""Backlog #1064 (b): `--cycle-break=y` merges, end to end.

Portage 3.0.84 ships `lib/portage/tests/emerge/test_cycle_break.py` with five
real-merge cases. These are the same five on the fixture pair
`dev-libs/p1064ft` (the freetype side: `IUSE=+hb`, `hb? ( p1064hb )`) and
`dev-libs/p1064hb` (needs `p1064ft`, records whether `p1064ft[hb]` was
installed when it was built). With the default USE the two form a cycle, and
`--cycle-break=y` builds `p1064ft` twice: first with `-hb`, then with `hb`.

Marker files in `$EROOT` make a build of `p1064ft` die, so one fixture serves
every scenario (the same trick as `test_980_merge_signal.py`).

The oracle is the on-disk state (VDB, world, mtimedb resume record, recorded
USE), which the two builds leave behind in a fixed order; it is not a capture
of Portage's output.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"

FT = "dev-libs/p1064ft-1"
HB = "dev-libs/p1064hb-1"


def _bare_root(tmp_path, name):
    """A root with nothing installed and an empty world file."""
    root = tmp_path / name
    portage_dir = root / "var/lib/portage"
    portage_dir.mkdir(parents=True)
    (portage_dir / "world").write_text("")
    return root


def _emerge(emerge_binary, root, tmp_path, *args):
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(FIXTURES_ROOT)
    env["ROOT"] = str(root)
    # One root: left alone, the running root is the host `/`, and every build
    # dependency would be planned there as well (#1110).
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["DISTDIR"] = str(FIXTURES_ROOT / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmp")
    run = subprocess.run(
        [str(emerge_binary), "--cycle-break=y", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    return run.returncode, run.stdout + run.stderr


def _installed(root, cpv):
    return (root / "var/db/pkg" / cpv).is_dir()


def _world(root):
    return (root / "var/lib/portage/world").read_text().split()


def _recorded_ft_use(root):
    """What `p1064hb` saw of `p1064ft[hb]` at its build time."""
    return (root / "usr/share/p1064hb/ft-use.txt").read_text().split()


def _ft_use(root):
    return (root / "usr/share/p1064ft/use.txt").read_text().split()


def _resume(root):
    path = root / "var/cache/edb/mtimedb"
    return json.loads(path.read_text()).get("resume")


def test_cycle_break_builds_the_first_pass_with_reduced_use(
    emerge_binary, tmp_path
):
    """Both packages install, `p1064ft` ends with `hb`, and `p1064hb` was built
    against the transient `-hb` instance."""
    root = _bare_root(tmp_path, "plain")
    rc, out = _emerge(emerge_binary, root, tmp_path, "dev-libs/p1064hb")
    assert rc == 0, out
    assert _installed(root, HB) and _installed(root, FT)
    assert _ft_use(root) == ["hb"]
    assert _recorded_ft_use(root) == ["-hb"]


def test_cycle_break_failed_final_build_stays_out_of_world_and_resume_keeps_it(
    emerge_binary, tmp_path
):
    """The transient build of a requested package is not recorded in world, so a
    failed final build leaves it out; the resume list forgets the transient
    build once it merged and keeps only the final one."""
    root = _bare_root(tmp_path, "world")
    (root / ".p1064-die-with-hb").write_text("")
    rc, out = _emerge(
        emerge_binary, root, tmp_path, "dev-libs/p1064ft", "dev-libs/p1064hb"
    )
    assert rc != 0, out
    assert _world(root) == ["dev-libs/p1064hb"], out
    resume = _resume(root)
    assert resume is not None, out
    assert [e[2] for e in resume["mergelist"]] == [FT], resume
    assert resume.get("cycle_break", []) == [], resume


def test_cycle_break_keep_going_merges_the_cycle_after_an_unrelated_failure(
    emerge_binary, tmp_path
):
    root = _bare_root(tmp_path, "keepgoing")
    rc, out = _emerge(
        emerge_binary,
        root,
        tmp_path,
        "--keep-going",
        "dev-libs/p1064broken",
        "dev-libs/p1064hb",
    )
    assert rc != 0, out
    assert not _installed(root, "dev-libs/p1064broken-1")
    assert _installed(root, HB), out
    assert _ft_use(root) == ["hb"]
    assert _recorded_ft_use(root) == ["-hb"]


def test_cycle_break_failed_transient_build_drops_what_needed_it(
    emerge_binary, tmp_path
):
    """With `--keep-going`, a failed transient build drops the final build and
    the package that needed the transient one."""
    root = _bare_root(tmp_path, "transient")
    (root / ".p1064-die-without-hb").write_text("")
    rc, out = _emerge(
        emerge_binary, root, tmp_path, "--keep-going", "dev-libs/p1064hb"
    )
    assert rc != 0, out
    assert not _installed(root, FT)
    assert not _installed(root, HB)
    assert "Traceback" not in out and "panicked" not in out, out
    # The notice wraps at 80 columns inside the long test root path.
    flat = re.sub(r"\s*\*\s*", " ", out)
    assert "dropped because it requires dev-libs/p1064ft" in flat, out


def test_cycle_break_resume_skipfirst_skips_the_final_build_too(
    emerge_binary, tmp_path
):
    """Skipping a failed transient build also skips the final build of the same
    package, and drops what needed the transient one."""
    root = _bare_root(tmp_path, "skipfirst")
    (root / ".p1064-die-without-hb").write_text("")
    rc, out = _emerge(emerge_binary, root, tmp_path, "dev-libs/p1064hb")
    assert rc != 0, out
    rc, out = _emerge(emerge_binary, root, tmp_path, "--resume", "--skipfirst")
    assert "circular dependencies" not in out, out
    assert "dropped due to" in out, out
    assert not _installed(root, FT)
    assert not _installed(root, HB)


def test_resume_skipfirst_drops_a_row_that_needed_the_skipped_one(
    emerge_binary, tmp_path
):
    """The same rule without a cycle: `schedbaddep` needs the failing
    `schedbad`, so skipping `schedbad` leaves it without its dependency."""
    root = _bare_root(tmp_path, "plain-skipfirst")
    rc, out = _emerge(emerge_binary, root, tmp_path, "dev-libs/schedbaddep")
    assert rc != 0, out
    rc, out = _emerge(emerge_binary, root, tmp_path, "--resume", "--skipfirst")
    assert "dropped due to" in out, out
    assert "dev-libs/schedbaddep-1.0 requires dev-libs/schedbad" in out, out
    assert not _installed(root, "dev-libs/schedbad-1.0")
    assert not _installed(root, "dev-libs/schedbaddep-1.0")
