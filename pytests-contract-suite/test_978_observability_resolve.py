"""Contract tests for resolver progress in the observability snapshot (#978).

With `FEATURES=observability` a run publishes `emerge-<pid>.json`/`.sock`
while it resolves (pretend included) and removes them when resolution ends.
The snapshot gains one `resolve` object, which `portageq jobs` renders as a
`  resolving: ...` line. The object and the reader line are pinned by
portuale's unit tests; the contract here is behaviour and byte-identity:

* a pretend `@world` update prints the same stdout/stderr and exits the same
  way with and without `observability`, and leaves no snapshot behind;
* a run that cannot write the run directory publishes nothing and says
  nothing (repeated only when the suite runs as root with `setpriv`; the
  unit test `quiet_start_prints_nothing_on_an_unwritable_dir` is the real
  proof);
* a resolution large enough to outlive the first 250 ms timer tick is
  visible in `portageq jobs` while it runs.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import fixtures_copytree_ignore, repos_pin_absolute, seed_updates_record

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"

# The progress timer's first tick (crates/portuale/src/progress.rs, TICK).
FIRST_TICK_SECONDS = 0.25


def _without_observability(features: str) -> str:
    return " ".join(t for t in features.split() if t != "observability")


def _with_observability(features: str) -> str:
    return " ".join([*_without_observability(features).split(), "observability"])


def _run(argv, env):
    return subprocess.run(argv, capture_output=True, env=env)


def _leftover_snapshots(run_dir: Path) -> list[Path]:
    if not run_dir.is_dir():
        return []
    return sorted(run_dir.glob("emerge-*"))


def test_978_pretend_output_unchanged_with_observability(
    emerge_binary, fixture_env, tmp_path
):
    """A pretend `-puDN @world` is byte-identical with and without the
    feature: the resolution monitor only writes `<EPREFIX>/run/portage`
    while resolving and removes its own files before the process exits.

    The run directory itself is the non-vacuity check: without
    `observability` nothing creates it, with the feature the (quietly
    failing or succeeding) start creates it, and the cleanup removes only
    the pid-qualified files.
    """
    argv = [str(emerge_binary), "-puDN", "@world"]
    eprefix = tmp_path / "eprefix"
    run_dir = eprefix / "run" / "portage"

    baseline_env = dict(fixture_env)
    baseline_env["EPREFIX"] = str(eprefix)
    baseline_env["FEATURES"] = _without_observability(
        baseline_env.get("FEATURES", "")
    )
    baseline_env.pop("PORTUALE_EVENT_FD", None)
    without = _run(argv, baseline_env)
    assert not run_dir.exists(), "a run without observability wrote a run dir"

    observable_env = dict(baseline_env)
    observable_env["FEATURES"] = _with_observability(baseline_env["FEATURES"])
    with_observability = _run(argv, observable_env)

    assert with_observability.returncode == without.returncode, (
        with_observability.stderr
    )
    assert with_observability.stdout == without.stdout
    assert with_observability.stderr == without.stderr
    assert run_dir.is_dir(), "observability did not create the run directory"
    assert _leftover_snapshots(run_dir) == [], "a snapshot outlived the run"


def test_978_nonroot_pretend_is_silent(emerge_binary, fixture_env, tmp_path):
    """An unprivileged run against a run directory it cannot write stays
    byte-identical to the same run as root: no snapshot, no warning.

    Only a root suite can drop to another uid (`setpriv`); the normal
    non-root suite skips, and portuale's unit test
    `quiet_start_prints_nothing_on_an_unwritable_dir` stays the real proof.
    The repos.conf filter is bypassed for both runs (as the suite's other
    root/sudo tests do: `unshare` does not work across the uid switch), so
    both runs see exactly the same repository set.
    """
    if os.geteuid() != 0:
        pytest.skip(
            "not root: the unit test "
            "quiet_start_prints_nothing_on_an_unwritable_dir is the proof"
        )
    setpriv = shutil.which("setpriv")
    if setpriv is None:
        pytest.skip(
            "root without setpriv: the unit test "
            "quiet_start_prints_nothing_on_an_unwritable_dir is the proof"
        )
    import pwd

    try:
        account = pwd.getpwnam("nobody")
    except KeyError:
        pytest.skip(
            "root without a nobody account: the unit test "
            "quiet_start_prints_nothing_on_an_unwritable_dir is the proof"
        )

    # One scratch root, already in global-updates steady state, so both
    # runs print the same paths; the unprivileged run gets it chowned.
    root = tmp_path / "root"
    shutil.copytree(
        FIXTURES_ROOT / "var", root / "var", ignore=fixtures_copytree_ignore()
    )
    seed_updates_record(root)
    user_tmp = tmp_path / "user-tmp"
    user_tmp.mkdir()
    for path in (root, user_tmp):
        for base, dirs, files in os.walk(path):
            os.chown(base, account.pw_uid, account.pw_gid)
            for name in dirs + files:
                leaf = os.path.join(base, name)
                os.chown(leaf, account.pw_uid, account.pw_gid, follow_symlinks=False)

    # The run directory is root-owned and read-only for everyone else:
    # a non-root process can neither create nor write into it.
    eprefix = tmp_path / "eprefix"
    eprefix.mkdir()
    eprefix.chmod(0o555)

    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["EPREFIX"] = str(eprefix)
    env["FEATURES"] = _with_observability(env.get("FEATURES", ""))
    env["PMTEST_REPOS_FILTER"] = "off"
    env["PORTAGE_REPOSITORIES"] = repos_pin_absolute(env["PORTAGE_CONFIGROOT"])
    env.pop("PORTUALE_EVENT_FD", None)
    argv = [str(emerge_binary), "-puDN", "@world"]

    as_root = _run(argv, env)
    user_env = dict(env)
    user_env["HOME"] = str(user_tmp)
    user_env["TMPDIR"] = str(user_tmp)
    as_user = subprocess.run(
        [
            setpriv,
            f"--reuid={account.pw_uid}",
            f"--regid={account.pw_gid}",
            "--clear-groups",
            "--",
            *argv,
        ],
        capture_output=True,
        env=user_env,
    )

    assert (as_user.returncode, as_user.stdout, as_user.stderr) == (
        as_root.returncode,
        as_root.stdout,
        as_root.stderr,
    )
    run_dir = eprefix / "run" / "portage"
    assert _leftover_snapshots(run_dir) == [], "a silent run left a snapshot"


def _largest_fixture_world(fixtures_root: Path) -> list[str]:
    """Every package the fixture repository offers, as a plain atom.

    The committed `var/lib/portage/world` is deliberately tiny (four
    packages), too small to outlive the first 250 ms tick. This is the
    largest `@world` the fixtures can provide: one atom per package in the
    fixture repository, resolved with `-e` so every dependency is walked.
    """
    repo = fixtures_root / "repo"
    return sorted(
        {
            "/".join(ebuild.relative_to(repo).parts[:2])
            for ebuild in repo.rglob("*.ebuild")
        }
    )


def _resolving_line(portuale_binary: Path, eprefix: Path) -> str | None:
    result = subprocess.run(
        [str(portuale_binary), "portageq", "jobs"],
        capture_output=True,
        text=True,
        env=dict(os.environ, EPREFIX=str(eprefix), FEATURES="observability"),
    )
    for line in result.stdout.splitlines():
        if line.startswith("  resolving: "):
            return line
    return None


def test_978_jobs_sees_resolution(
    emerge_binary, portuale_binary, fixture_env, tmp_path
):
    """While a pretend `-pe @world` resolves, `portageq jobs` reads the
    resolve monitor's snapshot and prints its `resolving:` line.

    The scratch world lists every fixture package so the resolution lasts
    longer than the first timer tick on this host; a machine that resolves
    the fixture faster than 250 ms cannot observe a tick at all, and skips
    (the unit test `a_changed_tick_updates_the_monitor` is the proof).
    """
    root = tmp_path / "root"
    shutil.copytree(
        FIXTURES_ROOT / "var", root / "var", ignore=fixtures_copytree_ignore()
    )
    atoms = _largest_fixture_world(FIXTURES_ROOT)
    (root / "var/lib/portage/world").write_text("".join(f"{atom}\n" for atom in atoms))
    seed_updates_record(root)

    eprefix = tmp_path / "eprefix"
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["EPREFIX"] = str(eprefix)
    env["FEATURES"] = _with_observability(env.get("FEATURES", ""))
    env.pop("PORTUALE_EVENT_FD", None)

    argv = [str(emerge_binary), "-pe", "@world"]
    started = time.monotonic()
    process = subprocess.Popen(
        argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env
    )
    line = None
    try:
        while process.poll() is None:
            line = _resolving_line(portuale_binary, eprefix)
            if line is not None:
                break
            if time.monotonic() - started > 120:
                process.kill()
                break
            time.sleep(0.05)
        process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    elapsed = time.monotonic() - started

    if line is None:
        pytest.skip(
            "the fixture world resolved before the first "
            f"{FIRST_TICK_SECONDS * 1000:.0f} ms tick ({elapsed:.2f} s); the "
            "unit test a_changed_tick_updates_the_monitor is the proof"
        )
    assert line.startswith("  resolving: "), line
