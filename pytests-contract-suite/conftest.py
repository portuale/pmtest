import configparser
import re
import fcntl
import getpass
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

# --- tmp/disk hygiene ----------------------------------------------------
#
# This has to run BEFORE `import corpus`: corpus.py snapshots the process
# environment at its own import time (`_HOST_ENV`) to tell "just inherited
# from the host" apart from "this call's own env" -- import it after
# $TMPDIR is set here, or that snapshot is the pre-override environment
# and $TMPDIR itself gets misclassified as case-specific, breaking every
# corpus lookup that goes through `fixture_env()`'s `dict(os.environ)`.
#
# A merge test chowns paths to root (this container has passwordless sudo,
# and real installed-file ownership is part of what is being tested), so
# once a session ends, pytest's own tmp cleanup -- which runs unprivileged
# -- cannot remove them: it renames the undeletable tree to `garbage-<uuid>`
# and leaves it forever. Those pile up run after run, and on a tmpfs /tmp
# (RAM-backed, a FIXED inode count independent of disk size) that is what
# actually exhausts inodes -- not test volume by itself (2026-09-15
# finding, see the memory note).
#
# Setting $TMPDIR is NOT enough to fix this: pytest's output-capture
# manager creates its own fd-swap tempfiles to capture conftest.py's own
# import (so a print/error during conftest loading is captured too), and
# doing so calls `tempfile.gettempdir()` -- which caches the OLD value --
# *before* this module's code ever runs. The only reliable hook is
# `config.option.basetemp`, which `TempPathFactory` reads directly and
# which bypasses `tempfile` entirely (this is exactly what `--basetemp`
# does from the command line).
#
# Three defenses, cheapest/most-targeted first:
#   1. reclaim what pytest itself could not, before this session's
#      basetemp is (re)created (needs sudo; best-effort without it --
#      never blocks a run, just leaves the old problem in place).
#   2. default that basetemp onto real disk, not tmpfs (`/var/tmp`, not
#      `/tmp`) -- real disk isn't RAM- and isn't capped at a fixed inode
#      count the way this host's tmpfs is. A fixed, reused path (no
#      `pytest-N` numbering) means there is only ever one directory to
#      reclaim, not an unbounded family of them.
#   3. a preflight space/inode check, so a filesystem that is genuinely
#      too full fails once, clearly, up front -- not as a cascade of
#      unrelated-looking OSErrors well into the run.
#
# `$PMTEST_TMPDIR` overrides the base directory; an explicit `--basetemp`
# on the command line is always respected instead (this suite manages its
# own default, never someone else's explicit choice). `$TMPDIR` is also
# defaulted the same way, as a courtesy to anything that still creates
# its own tempfiles directly (this repo's host-side shell scripts, a
# future test) -- harmless, since it plays no part in the basetemp fix
# above.
_TMP_BASE = os.environ.get("PMTEST_TMPDIR") or os.environ.get("TMPDIR") or "/var/tmp/pmtest"
_TMP_BASE_EXISTED = Path(_TMP_BASE).exists()
os.environ.setdefault("TMPDIR", _TMP_BASE)
# Plan #989: `PORTUALE_DETERMINISTIC=1` is the one switch that makes a run's
# output deterministic (the resolution time becomes `0.00`). Default it here,
# before `import corpus`, so every env built from `dict(os.environ)` carries
# it and it stays part of corpus.py's import-time host environment (out of
# every case identity, like $TMPDIR above). `test_deterministic_mode.py`
# removes it explicitly for the default-mode run.
os.environ.setdefault("PORTUALE_DETERMINISTIC", "1")
_BASETEMP = Path(_TMP_BASE) / "pytest-basetemp"
# Backlog #1034: portuale puts build logs in `<ROOT>/var/log/portuale` unless
# a log directory is set, and the Portage pins were recorded without one.
# An empty `PORTAGE_LOGDIR` switches log placement off in both managers.
# Set before `import corpus` so it stays out of every case identity.
os.environ["PORTAGE_LOGDIR"] = ""
# `emerge.log` goes to `/var/log` whatever `ROOT` is, so without this the
# merges of the suite would enter the host's own history (`genlop`, `qlop`).
os.environ["EMERGE_LOG_DIR"] = str(Path(_TMP_BASE) / "emerge-log")

# Backlog #564: the contract suite hides the host's installed system
# repos.conf (`/usr/share/portage/config/repos.conf`, which Portage
# merges with every run's config-root one) behind a per-invocation
# mount-namespace bind of a comments-only fixture file
# (`pytests-contract-suite/repos_filter.sh`, wrapping every PM applet
# below). Set here -- before `import corpus` -- so the variable is part
# of corpus.py's import-time host environment and stays out of every
# case identity (like $TMPDIR above); the file itself is written by the
# `_repos_conf_filter` session fixture, before any test runs.
os.environ.setdefault(
    "PMTEST_REPOS_FILTER_SRC", str(Path(_TMP_BASE) / "repos-filter-global.conf")
)
_REPOS_FILTER_SRC_PATH = Path(os.environ["PMTEST_REPOS_FILTER_SRC"])
_REPOS_FILTER_SRC_EXISTED = _REPOS_FILTER_SRC_PATH.exists()
REPOS_FILTER_SH = Path(__file__).resolve().parent / "repos_filter.sh"
_REPOS_FILTER_SRC_TEXT = (
    "# Backlog #564 filter: comments only, so neither manager sees a host repo.\n"
    "# (Portage merges this installed-system file with every run; binding\n"
    "# comments here keeps suite repo sets fixture-determined.)\n"
)

import corpus  # noqa: E402  (see the ordering note above)
from volatile_names import is_volatile_name  # noqa: E402

# Preflight thresholds (env-overridable -- "tune to what this machine
# actually has", not a number picked once and forgotten): a full
# contract-suite run's own tmp usage is on the order of 10-100k inodes
# and a few hundred MB in the steady state (post-reclaim); these leave
# comfortable headroom above that without being so tight that ordinary
# variance trips the warning.
_MIN_FREE_INODES_WARN = int(os.environ.get("PMTEST_MIN_FREE_INODES_WARN", 200_000))
_MIN_FREE_INODES_FAIL = int(os.environ.get("PMTEST_MIN_FREE_INODES", 20_000))
_MIN_FREE_BYTES_WARN = int(os.environ.get("PMTEST_MIN_FREE_BYTES_WARN", 2 * 1024**3))
_MIN_FREE_BYTES_FAIL = int(os.environ.get("PMTEST_MIN_FREE_BYTES", 200 * 1024**2))


def _sudo_rm_rf(path: Path) -> bool:
    """Best-effort privileged removal. `sudo -n` (non-interactive): never
    hang a run waiting on a password, and never require sudo to exist."""
    result = subprocess.run(
        ["sudo", "-n", "rm", "-rf", str(path)], capture_output=True, text=True
    )
    return result.returncode == 0 and not path.exists()


# --- global-updates steady state ---------------------------------------------
#
# Portage `_global_updates.py` runs on every `emerge`/`mrg` whose target
# root the invoking user may write (an owned root is unprivileged-mode
# `secpass` 2, `portage/data.py`), and portuale now does the same: the
# first run against a root applies `fixtures/repo/profiles/updates/*`
# (renaming tracked VDB entries, rewriting SLOTs), records each updates
# file's mtime under `mtimedb["updates"]`, and prints the `Performing
# Global Updates` block, while later runs print and move nothing. The
# seeded record below is the state a user is in after having run once,
# so the suite grades steady-state output deterministically.
#
# Record keys are the updates files' full paths, exactly as both
# managers read them (Portage `update.py::grab_updates` `myfile.path`;
# portuale `global_updates::changed_updates_files` `updpath.join(name)`),
# with whole-second mtimes on both sides.

def _fixture_repo_updates_dirs() -> "list[Path]":
    """Every `profiles/updates/` dir of the repos the fixture configroot
    serves (Portage `_global_updates.py::_do_global_updates` scans one
    per repo in `portdb` order). Locations come from the committed
    `repos.conf`; a relative one joins the fixture root the way both
    managers resolve it."""
    conf = FIXTURES_ROOT / "etc/portage/repos.conf/repos.conf"
    parser = configparser.ConfigParser()
    try:
        parser.read(conf, encoding="utf-8")
    except configparser.Error:
        return []
    dirs = []
    for section in parser.sections():
        try:
            location = parser.get(section, "location")
        except configparser.Error:
            continue
        loc = Path(location)
        if not loc.is_absolute():
            loc = FIXTURES_ROOT / location
        upd = loc / "profiles" / "updates"
        if upd.is_dir() and upd not in dirs:
            dirs.append(upd)
    return dirs


def fixture_updates_seed() -> dict:
    """`{updates-file path: whole-second mtime}` for every applicable
    fixture updates file (Portage `update.py::grab_updates` skips
    dotfiles and non-files; portuale additionally skips symlinks, which
    `DirEntry::file_type` reports as non-files -- none exist here)."""
    seed = {}
    for upd in _fixture_repo_updates_dirs():
        seed.update(_scan_updates_dir(upd))
    return seed


def _merge_updates_section(root, seed) -> dict:
    """Merge `seed` (`{updates-file path: mtime}`) into
    `root/var/cache/edb/mtimedb` under `updates`, keeping every other
    top-level key (see `seed_updates_record`). Like Portage's
    `prev_mtimes.update(timestamps)`, the record accumulates. The file
    is written the way Portage's `MtimeDB.commit` writes it (tab
    indent, sorted keys); an unreadable one starts fresh, like
    Portage's `_load`."""
    root = Path(root)
    edb = root / "var" / "cache" / "edb"
    edb.mkdir(parents=True, exist_ok=True)
    target = edb / "mtimedb"
    with open(edb / ".mtimedb.seed.lock", "w") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        current = data.get("updates")
        if not isinstance(current, dict):
            current = {}
        if all(current.get(key) == value for key, value in seed.items()):
            return seed
        current.update(seed)
        data["updates"] = current
        fd, tmp = tempfile.mkstemp(dir=str(edb), prefix=".mtimedb.tmp.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(json.dumps(data, ensure_ascii=False, indent="\t", sort_keys=True))
            os.chmod(tmp, 0o644)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return seed


def configroot_updates_dirs(configroot) -> "list[Path]":
    """The `profiles/updates` dirs of `configroot`, for a scratch
    configroot that mirrors the fixture layout (symlinked or copied
    repos): each fixture updates dir re-rooted under `configroot`.
    Runs through such a configroot compare record keys built from
    these paths, so `seed_updates_record(root,
    configroot_updates_dirs(configroot))` puts them in steady state."""
    dirs = []
    for upd in _fixture_repo_updates_dirs():
        try:
            rel = upd.relative_to(FIXTURES_ROOT)
        except ValueError:
            continue
        candidate = Path(configroot) / rel
        if candidate.is_dir() and candidate not in dirs:
            dirs.append(candidate)
    return dirs


def _scan_updates_dir(updates_dir) -> dict:
    """`{updates-file path: whole-second mtime}` for one updates dir,
    skipping dotfiles, non-files and symlinks like the managers do."""
    seed = {}
    try:
        names = sorted(os.listdir(updates_dir))
    except OSError:
        return seed
    for name in names:
        if name.startswith("."):
            continue
        path = Path(updates_dir) / name
        try:
            if path.is_symlink() or not path.is_file():
                continue
            seed[str(path)] = int(os.stat(path).st_mtime)
        except OSError:
            continue
    return seed


def seed_updates_record(root, updates_dirs=None) -> dict:
    """Merge the steady-state `updates` record into
    `root/var/cache/edb/mtimedb`, creating the file when absent and
    keeping every other top-level key (such as `resume`). The
    seed always covers every applicable fixture updates file
    (`fixture_updates_seed()`); a root whose configroot also serves
    repo copies under scratch paths passes their `profiles/updates`
    dirs as `updates_dirs`, since record keys are paths. The file is
    written in Portage's `MtimeDB.commit` shape, atomically
    (same-directory temporary plus rename, mode 0644) under an exclusive lock so parallel suite workers
    converge instead of racing; a record that already covers the seed
    is left untouched. Returns the seed map. Entries for repos a root
    never serves are ignored by both managers, so overseeding is safe
    and builders seed unconditionally."""
    seed = fixture_updates_seed()
    for updates_dir in updates_dirs or ():
        seed.update(_scan_updates_dir(updates_dir))
    if not seed:
        return seed
    return _merge_updates_section(root, seed)


def _reclaim_portuale_bin_overlays(base: Path) -> None:
    """Every `emerge`/`ebuild` invocation makes its own PATH overlay at
    `$TMPDIR/portuale-bin.<random>` (`ebuild_phases.rs::bin_dir()`) and never
    removes it -- a real, per-process leak in the PM under test, not an
    artifact of this harness. It hid inside the general churn of the
    default `/tmp`; relocating TMPDIR made it the majority of what a full
    run leaves behind (~1000 tiny dirs for two runs of this suite alone).
    Unprivileged (portuale itself runs as this user in these tests, no
    chown involved) -- swept here anyway since nothing else ever will."""
    for stale in base.glob("portuale-bin.*"):
        shutil.rmtree(stale, ignore_errors=True)


# --- host guards ---------------------------------------------------------------
#
# Global updates run before every emerge: Portage's `run_action`
# applies `profiles/updates/*` moves to the target root and to the
# running root, then records each updates file's mtime under
# `mtimedb["updates"]` and commits the running root's mtimedb. As root
# with `PORTAGE_RUNNING_ROOT=/` (several suite tests set it on purpose,
# and many build their env from `os.environ`), a suite run would apply
# the host's unrecorded updates and rewrite the host's
# `/var/cache/edb/mtimedb`. Two guards, both session-wide:
#
# A. Refuse to start as root unless `PMTEST_ALLOW_ROOT=1` is set,
#    checked first in `pytest_configure` below.
# B. Fingerprint the host paths global updates would write and compare
#    at session end; any difference fails the session. Read-only: never
#    writes to either path. Under xdist only the controller
#    fingerprints (workers see `workerinput` on their config).

_HOST_MTIMEDB = Path("/var/cache/edb/mtimedb")
_HOST_VDB_DIR = Path("/var/db/pkg")


def root_guard_message(euid, env=None) -> str | None:
    """Why this session must not start, or `None` when it may.

    Pure (takes the uid and env as arguments) so unit tests pin the
    decision table without faking the process uid: root without
    `PMTEST_ALLOW_ROOT=1` gets the refusal text, anything else gets
    `None`. `env` defaults to the process environment.
    """
    if euid != 0:
        return None
    if (env if env is not None else os.environ).get("PMTEST_ALLOW_ROOT") == "1":
        return None
    return (
        "refusing to run the contract suite as root: global updates run "
        "before every emerge and would apply the host's unrecorded "
        "profiles/updates moves and rewrite the host's "
        "/var/cache/edb/mtimedb. Run as a normal user, or set "
        "PMTEST_ALLOW_ROOT=1 to take responsibility for the host."
    )


def _sentinel_paths() -> tuple[Path, Path]:
    """The `(mtimedb, vdb dir)` the session sentinel watches.

    `PMTEST_HOST_SENTINEL_PATHS` (`"<mtimedb>:<vdb dir>"`) redirects
    both; it exists only so the sentinel's own tests can point it at
    scratch paths, never for normal runs.
    """
    override = os.environ.get("PMTEST_HOST_SENTINEL_PATHS")
    if override:
        parts = override.split(os.pathsep)
        if len(parts) >= 2 and parts[0] and parts[1]:
            return Path(parts[0]), Path(parts[1])
    return _HOST_MTIMEDB, _HOST_VDB_DIR


def fingerprint_host_state() -> dict:
    """Fingerprint the `_sentinel_paths()` host paths: the mtimedb
    file's existence, size, mtime_ns and sha256, plus the vdb
    directory's own mtime_ns (a move or slotmove changes it).
    Read-only; a missing file is a valid state (`exists: False`)."""
    mtimedb, vdb_dir = _sentinel_paths()
    try:
        digest = hashlib.sha256()
        with open(mtimedb, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 16), b""):
                digest.update(chunk)
        stat = os.stat(mtimedb)
    except OSError:
        mtimedb_state: dict = {"path": str(mtimedb), "exists": False}
    else:
        mtimedb_state = {
            "path": str(mtimedb),
            "exists": True,
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "sha256": digest.hexdigest(),
        }
    try:
        vdb_stat = os.stat(vdb_dir)
    except OSError:
        vdb_state: dict = {"path": str(vdb_dir), "exists": False}
    else:
        vdb_state = {
            "path": str(vdb_dir),
            "exists": True,
            "mtime_ns": vdb_stat.st_mtime_ns,
        }
    return {"mtimedb": mtimedb_state, "vdb": vdb_state}


def diff_host_state(before: dict, after: dict) -> list[str]:
    """One human-readable line per sentinel path whose fingerprint
    changed between session start (`before`) and end (`after`);
    empty when nothing changed."""
    changes = []
    for key in ("mtimedb", "vdb"):
        old, new = before.get(key, {}), after.get(key, {})
        if old == new:
            continue
        path = new.get("path", old.get("path", key))
        if old.get("exists") != new.get("exists"):
            then = "missing" if not old.get("exists") else "present"
            now = "missing" if not new.get("exists") else "present"
            changes.append(f"{key} {path}: {then} at session start, {now} at session end")
            continue
        details = []
        for field in ("size", "mtime_ns", "sha256"):
            if old.get(field) != new.get(field):
                old_value, new_value = old.get(field), new.get(field)
                if (
                    field == "sha256"
                    and isinstance(old_value, str)
                    and isinstance(new_value, str)
                ):
                    old_value, new_value = old_value[:12], new_value[:12]
                details.append(f"{field} {old_value} -> {new_value}")
        changes.append(f"{key} {path} changed: {'; '.join(details) or 'metadata changed'}")
    return changes


_host_sentinel_before: dict | None = None


def pytest_sessionstart(session):
    """Fingerprint the host sentinel paths (controller only under xdist)."""
    global _host_sentinel_before
    if hasattr(session.config, "workerinput"):
        return
    _host_sentinel_before = fingerprint_host_state()


def pytest_sessionfinish(session, exitstatus):
    """Fail the session if the host sentinel paths changed underneath
    it (controller only under xdist). Setting `session.exitstatus`
    here changes the process exit code, since pytest returns it after
    running this hook."""
    if hasattr(session.config, "workerinput"):
        return
    session.config.stash[_SESSION] = session
    global _host_sentinel_before
    before = _host_sentinel_before
    _host_sentinel_before = None
    if before is None:
        return
    changes = diff_host_state(before, fingerprint_host_state())
    if not changes:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.section("host sentinel: host paths changed during the session")
        for line in changes:
            reporter.line(f"  - {line}")
    else:  # pragma: no cover - terminalreporter is always present in practice
        print(
            "[pmtest] host sentinel: host paths changed during the session:",
            *changes,
            sep="\n  - ",
            file=sys.stderr,
        )
    if not session.exitstatus:
        session.exitstatus = 1


# The controller's session, for its exit status in `pytest_unconfigure`.
_SESSION = pytest.StashKey()


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """Leave no session scratch behind, including root-owned files from a
    test that ran through sudo. A failed run keeps it as evidence; the next
    run with the same basetemp reclaims it."""
    if hasattr(config, "workerinput"):
        return
    basetemp = config.option.basetemp
    session = config.stash.get(_SESSION, None)
    if basetemp and session is not None and session.exitstatus:
        print(f"[pmtest] the run failed, its files are kept in {basetemp}")
    elif basetemp:
        path = Path(basetemp)
        if path.resolve() != Path("/") and path.exists():
            shutil.rmtree(path, ignore_errors=True)
            if path.exists():
                _sudo_rm_rf(path)
    if not _REPOS_FILTER_SRC_EXISTED:
        try:
            _REPOS_FILTER_SRC_PATH.unlink()
        except OSError:
            pass
    if not _TMP_BASE_EXISTED:
        try:
            Path(_TMP_BASE).rmdir()
        except OSError:
            pass


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """Refuse a run as root first; then point pytest's own
    `tmp_path`/`tmp_path_factory` machinery at a single, reused,
    real-disk directory (see the module docstring above for why this
    has to happen here, via `config.option.basetemp`, rather than via
    `$TMPDIR`), reclaiming it from any previous session first; then
    fail fast on a filesystem that is already too full to run on at
    all.

    The root refusal runs before the reclaim and the updates-record
    seeding below touch anything, so a refused session leaves no
    trace.

    `tryfirst=True` + module-level registration order isn't a guarantee
    pytest documents, so this doesn't *rely* on running before
    `_pytest.tmpdir`'s own `pytest_configure` -- if our sudo reclaim
    can't fully clear `_BASETEMP` (no sudo, or something still holds a
    lock on it), this falls back to leaving `config.option.basetemp`
    alone entirely, i.e. pytest's own default `/tmp` numbered-dir
    behaviour, rather than risking a hard crash from a half-wiped fixed
    path with no retry."""
    refusal = root_guard_message(os.geteuid())
    if refusal is not None:
        pytest.exit(refusal, returncode=4)
    if config.option.basetemp is None:
        _TMP_BASE_PATH = Path(_TMP_BASE)
        _TMP_BASE_PATH.mkdir(parents=True, exist_ok=True)
        _reclaim_portuale_bin_overlays(_TMP_BASE_PATH)
        # Steady-state global-updates record for the shared fixture tree
        # (see `_seed_fixture_updates_record`): merged, never deleted, so
        # a worker starting late cannot wipe what an early worker seeded
        # while another worker's tests are running.
        seed_updates_record(FIXTURES_ROOT)
        if not _BASETEMP.exists() or _sudo_rm_rf(_BASETEMP):
            config.option.basetemp = str(_BASETEMP)
        else:
            print(
                f"[pmtest] could not reclaim {_BASETEMP} (no sudo?) -- "
                "falling back to pytest's own default tmp location",
                file=sys.stderr,
            )

    try:
        st = os.statvfs(_TMP_BASE)
    except OSError:
        return
    free_inodes = st.f_favail
    free_bytes = st.f_bavail * st.f_frsize
    if free_inodes < _MIN_FREE_INODES_FAIL or free_bytes < _MIN_FREE_BYTES_FAIL:
        raise pytest.UsageError(
            f"{_TMP_BASE}: only {free_inodes:,} free inodes / "
            f"{free_bytes / 1024**2:,.0f} MiB free -- too low to run the suite. "
            f"Free space there, or point PMTEST_TMPDIR at a filesystem with more "
            f"headroom (see USAGE.AGENTS.md, \"Spazio /tmp\")."
        )
    if free_inodes < _MIN_FREE_INODES_WARN or free_bytes < _MIN_FREE_BYTES_WARN:
        print(
            f"[pmtest] warning: {_TMP_BASE} is getting low -- "
            f"{free_inodes:,} free inodes / {free_bytes / 1024**2:,.0f} MiB free",
            file=sys.stderr,
        )


REPO_ROOT = Path(__file__).resolve().parents[1]
# PM registry: which package manager is under test is decided there, not
# by hardcoded paths. The active entry is selected via PMTEST_PM
# (default: "portuale"); see managers/README.md.
sys.path.insert(0, str(REPO_ROOT / "managers"))
import registry  # noqa: E402  (pmtest root is not a package)

VERSIONS_PYTHON_HARNESS = REPO_ROOT / "python-harness" / "versions_harness.py"
ATOM_PYTHON_HARNESS = REPO_ROOT / "python-harness" / "atom_harness.py"
USE_REDUCE_PYTHON_HARNESS = REPO_ROOT / "python-harness" / "use_reduce_harness.py"
REQUIRED_USE_PYTHON_HARNESS = REPO_ROOT / "python-harness" / "required_use_harness.py"
# The *_harness_python fixtures go through the answer cache (backlog #448):
# a hit replays Portage's recorded answer; PMTEST_PORTAGE_CACHE=off runs live.
CACHED_HARNESS = REPO_ROOT / "python-harness" / "cached_harness.py"
FIXTURES_ROOT = REPO_ROOT / "fixtures"

# Config variables portuale now honours from the process environment
# (Portage `config.regenerate()`'s `env` USE_ORDER layer -- see
# portage-profile's `ENV_INCREMENTAL_VARS`/`ENV_SCALAR_VARS`). A test
# runner's own environment must not leak into the fixture config, so
# these are stripped process-wide for the whole test session; a test
# that specifically exercises an env override sets the var explicitly.
_ENV_CONFIG_VARS = (
    "USE", "ACCEPT_KEYWORDS", "USE_EXPAND", "USE_EXPAND_UNPREFIXED",
    "USE_EXPAND_IMPLICIT", "USE_EXPAND_HIDDEN", "IUSE_IMPLICIT",
    "ACCEPT_LICENSE", "ACCEPT_PROPERTIES", "ACCEPT_RESTRICT",
    "PKGDIR", "PORTAGE_LOGDIR", "PORTUALE_LOGDIR", "PORT_LOGDIR", "PORTAGE_BINHOST", "PORTAGE_NICENESS",
    "PORTAGE_IONICE_COMMAND", "PORTAGE_SCHEDULING_POLICY",
    "PORTAGE_SCHEDULING_PRIORITY", "PORTAGE_ELOG_SYSTEM", "PORTAGE_ELOG_CLASSES",
    "PORTAGE_ELOG_MAILURI", "FEATURES", "CHOST", "CBUILD", "CTARGET",
    "CFLAGS", "CXXFLAGS", "CPPFLAGS", "LDFLAGS", "FFLAGS", "FCFLAGS",
    "MAKEOPTS", "EMERGE_DEFAULT_OPTS", "PORTAGE_RSYNC_EXTRA_OPTS",
    "GENTOO_MIRRORS", "VIDEO_CARDS", "PYTHON_TARGETS", "PYTHON_SINGLE_TARGET",
    "LINGUAS", "L10N", "CPU_FLAGS_X86", "ELIBC", "KERNEL", "USERLAND", "ABI_X86",
    "BINPKG_FORMAT", "BINPKG_COMPRESS", "BINPKG_COMPRESS_FLAGS",
    "PORTAGE_BZIP2_COMMAND", "PORTAGE_BUNZIP2_COMMAND",
    "CONFIG_PROTECT", "CONFIG_PROTECT_MASK", "ENV_UNSET",
    # Backlog #564: ambient `PORTAGE_REPOSITORIES` replaces both repos.conf
    # files outright (Portage `load_repository_config`; portuale honours it
    # too now), so an inherited one would silently re-scope every fixture
    # run. A test that exercises it sets the var explicitly in its own env.
    "PORTAGE_REPOSITORIES",
)


# Markers, not a full inventory: enough to catch a tree that is there
# but is not the fixture tree (an empty clone, a half-finished checkout).
_FIXTURE_MARKERS = (
    "repo/profiles/make.defaults",
    "repo/metadata/md5-cache",
    "etc/portage/make.conf",
    "var/db/pkg",
)


@pytest.fixture(scope="session", autouse=True)
def _require_fixture_tree():
    """Fail the session, once and with the reason, on a missing or wrong
    fixture tree.

    Every case in this suite reads `fixtures/`; without this the whole
    run turns into a pile of unrelated file-not-found failures. The same
    tree is what the PM's own Rust tests read, through a `fixtures`
    symlink in its checkout."""
    if not FIXTURES_ROOT.is_dir():
        pytest.fail(f"fixture tree missing: {FIXTURES_ROOT}")
    missing = [m for m in _FIXTURE_MARKERS if not (FIXTURES_ROOT / m).exists()]
    if missing:
        pytest.fail(
            f"fixture tree at {FIXTURES_ROOT} is missing {', '.join(missing)}: "
            "it exists, but it is not the fixture tree this suite grades against"
        )


def fixtures_copytree_ignore(*extra) -> "callable":
    """`ignore=` for copies of the fixture tree (or its `var` subtree):
    skip runtime state that concurrent suite runs create and delete --
    the vdb lockfile and its hardlink/inode-probe siblings, the
    updates-record seeder's lock and temp files. A copy that lists such a
    name just as its owner deletes it dies with ENOENT, and a lock that is
    copied anyway is not transferable state (backlog #754, #757). The
    rule is `volatile_names.is_volatile_name`, shared with the bed's
    `check-world-mutants.py` and pinned against portuale's `vdb_rw.rs` by
    `test_volatile_names.py`. All live under gitignored paths; none is
    fixture state a copy must carry. `extra` appends site-specific names
    (for example `mtimedb`, where the copy must start record-free)."""
    extra_ignore = shutil.ignore_patterns(*extra)

    def ignore(directory, names):
        skipped = {n for n in names if is_volatile_name(n)}
        return skipped | set(extra_ignore(directory, names))

    return ignore


@pytest.fixture(scope="session", autouse=True)
def _seed_fixture_updates_record():
    """Steady-state global-updates record for the shared fixture tree.

    The first `emerge`/`mrg` run against a root applies
    `profiles/updates/*`, records each file's mtime under
    `mtimedb["updates"]`, and prints the `Performing Global Updates`
    block; later runs print and move nothing (Portage
    `lib/portage/_global_updates.py`, `_do_global_updates` with
    `prev_mtimes`, `lib/portage/update.py::grab_updates`). Seeding the
    record before any test runs puts the suite in the post-first-run
    state, so exact-output pins grade steady-state text and no run
    renames the tracked fixture VDB entries. The merge is atomic
    (temporary plus rename) and idempotent under parallel workers (an
    exclusive lock; a covering record is left untouched -- see
    `seed_updates_record`, which tests with their own scratch roots
    call directly). The updates file itself stays: read-time move pins
    depend on it. The seeded file lives under the gitignored
    `fixtures/var/cache/` and stays untracked.
    """
    seed_updates_record(FIXTURES_ROOT)
    yield


def repos_pin_text(fixtures_root) -> str:
    """The merged text of the fixture `repos.conf` dir (sorted file
    order) for `PORTAGE_REPOSITORIES` pinning. Only for tests that
    cannot enter the suite's repos.conf filter namespace (raw-pty exit
    latency, ssh ownership checks, direct-binary dispatch): bypass + pin
    keeps their repo set hermetic without namespaces. The sections and
    config-root-relative locations match the on-disk file exactly."""
    parts = []
    repos_dir = Path(fixtures_root) / "etc/portage/repos.conf"
    for path in sorted(p for p in repos_dir.rglob("*") if p.is_file()):
        parts.append(path.read_text())
    return "\n".join(parts)


def repos_pin_absolute(config_root) -> str:
    """`repos_pin_text` with every location absolute, for a run whose
    config root is a copy of `config_root`, or that sets no config root."""
    return re.sub(
        r"(?m)^location = (?!/)",
        f"location = {config_root}/",
        repos_pin_text(config_root),
    )


@pytest.fixture(scope="session", autouse=True)
def _repos_conf_filter():
    """Backlog #564: hide the host's installed system repos.conf from
    every PM invocation (see `repos_filter.sh`).

    Writes the comments-only fixture file the filter binds over the host
    path, then probes the mount-namespace wrapper once. When user
    namespaces are unavailable the session fails loudly here -- running
    unfiltered would silently make every repo set host-dependent. An
    explicit `PMTEST_REPOS_FILTER=off` in the launching environment opts
    out (the sudo/real-root pass, which cannot enter a user namespace);
    the per-test bypass for those tests sets the same variable.
    """
    src = Path(os.environ["PMTEST_REPOS_FILTER_SRC"])
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(_REPOS_FILTER_SRC_TEXT)
    if os.environ.get("PMTEST_REPOS_FILTER", "on") == "off":
        yield
        return
    probe = subprocess.run(
        [str(REPOS_FILTER_SH), "/bin/true", "/bin/true"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.fail(
            "backlog #564 repos.conf filter unavailable: "
            f"`repos_filter.sh /bin/true` failed (rc {probe.returncode}: "
            f"{probe.stderr.strip()}): user namespaces are required; "
            "run with PMTEST_REPOS_FILTER=off to opt out explicitly, "
            "never silently unfiltered"
        )
    yield


@pytest.fixture(scope="session", autouse=True)
def _isolate_config_env():
    """Strip any inherited make.conf-style config vars for the session."""
    for name in _ENV_CONFIG_VARS:
        os.environ.pop(name, None)
    # No log directory: the Portage pins were recorded without one, and
    # portuale's default (`<ROOT>/var/log/portuale`) would otherwise put
    # logs under a fixture ROOT. A test that exercises it sets the
    # variable itself.
    os.environ["PORTAGE_LOGDIR"] = ""
    yield


def _resolved(what, kind):
    """`registry.<what>(kind)`, with registry errors in pytest's idiom.

    A `NotProvided` is the entry saying it cannot offer this binary at
    all (a prebuilt reference PM has no neutral harness): that is a skip,
    with the reason the registry gave. Anything else is a real
    misconfiguration and fails the run.
    """
    try:
        return getattr(registry, what)(kind) if kind else getattr(registry, what)()
    except registry.NotProvided as exc:
        pytest.skip(str(exc))
    except registry.RegistryError as exc:
        pytest.fail(str(exc))


def _pm_harness(harness):
    """Neutral CLI harness binary of the active PM (skips if it ships none)."""
    return _resolved("harness", harness)


def _pm_applet(kind):
    """emerge/ebuild/mrg entry point of the active PM."""
    return _resolved("applet", kind)


def _applet_launcher(kind, tmp_path_factory):
    """A real `kind` launcher for the active PM's applet, so tests exercise
    the same argv[0]-dispatch path a real installation would use -- through
    the backlog #564 repos.conf filter (`repos_filter.sh`), which hides the
    host's installed system repos.conf in a per-invocation mount namespace.
    `PMTEST_REPOS_FILTER=off` bypasses the filter (the sudo/real-root
    tests, since `sudo` does not work inside a user namespace).

    The launcher is Python, not shell: POSIX shells reset `$PWD` at
    startup when it names a nonexistent dir, which would clobber the
    title tests' fake `PWD`. Python preserves the environment byte for
    byte; the real `$PWD` travels to the helper in `_PMTEST_SAVED_PWD`
    (restored and unset at every exec point there)."""
    target = _pm_applet(kind)
    link_dir = tmp_path_factory.mktemp(f"{kind}-symlink")
    link = link_dir / kind
    # The filter-src path is baked in (not inherited): tests that build a
    # minimal child env from scratch would otherwise drop it and the
    # helper would have nothing to bind. The interpreter is absolute
    # (`sys.executable`, not `env python3`) so a scrubbed `PATH` cannot
    # break the launch either.
    link.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"REAL = {str(target)!r}\n"
        f"HELPER = {str(REPOS_FILTER_SH)!r}\n"
        # The filter-src path is baked in (not inherited): tests that build
        # a minimal child env from scratch would otherwise drop it and the
        # helper would have nothing to bind.
        f"SRC = {os.environ['PMTEST_REPOS_FILTER_SRC']!r}\n"
        "env = dict(os.environ)\n"
        'env["PMTEST_REPOS_FILTER_SRC"] = SRC\n'
        'env.setdefault("PWD", os.getcwd())\n'
        'env["_PMTEST_SAVED_PWD"] = env["PWD"]\n'
        "argv0 = sys.argv[0]\n"
        "os.execve(HELPER, [HELPER, REAL, argv0, *sys.argv[1:]], env)\n"
    )
    link.chmod(0o755)
    return link


@pytest.fixture(scope="session")
def versions_harness_rust() -> Path:
    return _pm_harness("versions")


@pytest.fixture(scope="session")
def versions_harness_python() -> list[str]:
    return [sys.executable, str(CACHED_HARNESS), "versions"]


@pytest.fixture(scope="session")
def atom_harness_rust() -> Path:
    return _pm_harness("atom")


@pytest.fixture(scope="session")
def atom_harness_python() -> list[str]:
    return [sys.executable, str(CACHED_HARNESS), "atom"]


@pytest.fixture(scope="session")
def use_reduce_harness_rust() -> Path:
    return _pm_harness("use_reduce")


@pytest.fixture(scope="session")
def use_reduce_harness_python() -> list[str]:
    return [sys.executable, str(CACHED_HARNESS), "use_reduce"]


@pytest.fixture(scope="session")
def required_use_harness_rust() -> Path:
    return _pm_harness("required_use")


@pytest.fixture(scope="session")
def required_use_harness_python() -> list[str]:
    return [sys.executable, str(CACHED_HARNESS), "required_use"]


@pytest.fixture(scope="session")
def portuale_binary() -> Path:
    """The active PM's own product binary (multicall dispatch target).

    Historically the portuale multicall binary; now resolved through the
    registry: an explicit `binary` key wins, else the `emerge` applet
    path (the same binary for multicall PMs), else a cargo build."""
    return _resolved("product_binary", None)


@pytest.fixture(scope="session")
def emerge_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _applet_launcher("emerge", tmp_path_factory)


@pytest.fixture(scope="session")
def ebuild_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _applet_launcher("ebuild", tmp_path_factory)


@pytest.fixture(scope="session")
def mrg_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _applet_launcher("mrg", tmp_path_factory)


@pytest.fixture(autouse=True)
def _corpus_context(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory):
    """Tell `corpus.py` which test is running (entries are keyed by node
    id) and where pytest's base temp is (normalised to `<TMP>`)."""
    corpus.set_basetemp(str(tmp_path_factory.getbasetemp()))
    token = corpus.current_nodeid.set(request.node.nodeid)
    yield
    corpus.current_nodeid.reset(token)



def pytest_terminal_summary(terminalreporter, exitstatus, config):
    corpus.write_blessed()
    corpus.write_harvest()
    if corpus.drifted:
        terminalreporter.section("corpus drift (flagged for review)")
        for line in corpus.drifted:
            terminalreporter.line(line)
        terminalreporter.line(
            "Rust output differs from the harvested Rust==Python-reference agreement "
            "(pytests-contract-suite/corpus.py). Review, then re-run with PORTUALE_CORPUS_BLESS=1 "
            "to accept."
        )


@pytest.fixture(autouse=True)
def _no_clean_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Portage `emerge -C`/`--depclean`/`--prune` run a `CLEAN_DELAY`-second
    countdown (default 5) before removing anything. Pin it to 0 for the
    whole suite so removal tests don't each sleep -- Portage's own
    test infra does the same."""
    monkeypatch.setenv("CLEAN_DELAY", "0")


@pytest.fixture
def fixtures_root() -> Path:
    """fixtures/, for tests that copy a committed fixture file
    (e.g. a real `.tbz2`/`.gpkg.tar`) into an ad-hoc tree."""
    return FIXTURES_ROOT


@pytest.fixture
def fixture_env() -> dict[str, str]:
    """PORTAGE_CONFIGROOT/ROOT pointed at fixtures, the synthetic
    repo+vdb tree the emerge --pretend contract is tested against.
    DISTDIR points at the committed fixtures/distfiles/ so the
    `f`/`F` fetch-restrict bracket column has a deterministic on-disk
    state to check against.

    PORTAGE_RUNNING_ROOT is pinned to the same fixture ROOT: portuale
    now routes BDEPEND/IDEPEND against the running root whenever it
    differs from the target ROOT (Portage EAPI-7+ does this
    unconditionally -- see running_root_from_env's doc comment), so
    without this pin every fixture-ROOT test would consult the real
    host's /var/db/pkg and lose determinism. A test that specifically
    exercises a cross-root build overrides PORTAGE_RUNNING_ROOT itself."""
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(FIXTURES_ROOT)
    env["ROOT"] = str(FIXTURES_ROOT)
    env["PORTAGE_RUNNING_ROOT"] = str(FIXTURES_ROOT)
    env["DISTDIR"] = str(FIXTURES_ROOT / "distfiles")
    return env


def with_other_running_root(env: dict[str, str]) -> dict[str, str]:
    """`env` with the running root spelled so portuale does not take it for
    `ROOT`, though it is the same tree. Only on a root that is not the running
    one does a `!!` blocker get the removal that satisfies it (#1183)."""
    root = Path(env["ROOT"])
    return {**env, "PORTAGE_RUNNING_ROOT": f"{root}/../{root.name}"}


def write_repo_categories(repo: Path) -> Path:
    """Write `profiles/categories` for an ad-hoc test repo: the sorted
    union of its ebuild-bearing category dirs (backlog #571: Portage
    masks every package whose category is not listed, so a synthetic
    repo without the file resolves nothing -- the same shape the
    committed fixtures carry since Task 11a). Call after the ebuilds
    are written; returns `repo` for inline use. Non-category top dirs
    (`profiles`, `metadata`, `eclass`, ...) are skipped like the
    `test_fixture_categories.py` guard does."""
    cats = []
    for child in sorted(repo.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name in (
            "eclass", "profiles", "metadata", "licenses", "scripts", "distfiles",
        ):
            continue
        if next(child.rglob("*.ebuild"), None) is not None:
            cats.append(child.name)
    (repo / "profiles").mkdir(parents=True, exist_ok=True)
    (repo / "profiles" / "categories").write_text("".join(c + "\n" for c in cats))
    return repo
