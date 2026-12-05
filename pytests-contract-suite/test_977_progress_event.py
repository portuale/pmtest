"""Contract tests for the opt-in resolver progress event (plan 02.977 S3).

With `PORTUALE_EVENT_FD` naming an inherited descriptor, `emerge` writes one
JSON progress line per meaningful change and nothing else changes: the
pretend output stays byte-identical, and a real merge's phases and VDB
environment never see the variable or the descriptor. The line's field set,
types and phase vocabulary come from the plan's §5.1 shape, not from
Portage. Since #983 the same pipe also carries `plan`, `pkg_start` and the
other structured events; those are graded by `test_983_events.py` and skipped
here.
"""

import bz2
import fcntl
import json
import os
import shutil
import subprocess
from pathlib import Path

from conftest import fixtures_copytree_ignore

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"

# The exact §5.1 line, in the order the writer emits it.
PROGRESS_FIELDS = [
    "ev",
    "phase",
    "nodes",
    "deps",
    "restarts",
    "max_restarts",
    "elapsed_ms",
]
PROGRESS_PHASES = {"index", "resolve", "order"}
NUMERIC_FIELDS = ("nodes", "deps", "restarts", "max_restarts", "elapsed_ms")


def _event_pipe():
    """A pipe whose write end sits at a high descriptor.

    `ls -l /proc/self/fd` opens the directory it lists, which takes the
    lowest free descriptor (usually 3). Keeping the pipe far above that
    makes "this descriptor number is not open in the phase" mean the pipe,
    not whatever `ls` grabbed for itself.
    """
    read_end, write_end = os.pipe()
    high = fcntl.fcntl(write_end, fcntl.F_DUPFD, 100)
    os.close(write_end)
    return read_end, high


def _run_with_event_fd(argv, env, timeout=600):
    """Runs `argv` with the pipe's write end as `PORTUALE_EVENT_FD`.

    The parent keeps the write end open until the child exits, then closes
    it and drains the read end to EOF. Returns the completed process and the
    bytes the child wrote to the pipe.
    """
    read_end, write_end = _event_pipe()
    pipe_target = os.readlink(f"/proc/self/fd/{write_end}")
    child_env = dict(env)
    child_env["PORTUALE_EVENT_FD"] = str(write_end)
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            env=child_env,
            pass_fds=(write_end,),
            timeout=timeout,
        )
    finally:
        os.close(write_end)
        with os.fdopen(read_end, "rb") as stream:
            events = stream.read()
    return result, events, write_end, pipe_target


def _progress_lines(raw):
    """Parses every written line and checks the contract shape of the
    `progress` ones.

    The pipe also carries the #983 events (`plan`, `pkg_start`, ...), which
    `test_983_events.py` grades; this helper ignores them and requires at
    least one `progress` line. Each such line must be one JSON object with
    exactly the §5.1 fields, in order, with the planned types and
    vocabulary. Returns the parsed progress objects.
    """
    lines = [line for line in raw.decode("utf-8").splitlines() if line.strip()]
    assert lines, "the event pipe received no event line"
    parsed = []
    for line in lines:
        event = json.loads(line)
        if event.get("ev") != "progress":
            continue
        assert list(event) == PROGRESS_FIELDS, event
        assert isinstance(event["ev"], str)
        assert isinstance(event["phase"], str)
        assert event["phase"] in PROGRESS_PHASES, event
        for field in NUMERIC_FIELDS:
            assert type(event[field]) is int, event
            assert event[field] >= 0, event
        assert event["restarts"] <= event["max_restarts"], event
        parsed.append(event)
    assert parsed, "the event pipe received no progress line"
    return parsed


def test_the_progress_event_keeps_pretend_output_byte_identical(
    emerge_binary, fixture_env
):
    """`emerge -p -N -u -D @world` over the fixture tree resolves the same
    way with and without the event variable: stdout and stderr are the clean
    output plus one side channel, never a byte more."""
    argv = [str(emerge_binary), "-p", "-N", "-u", "-D", "@world"]
    baseline_env = dict(fixture_env)
    baseline_env.pop("PORTUALE_EVENT_FD", None)
    without = subprocess.run(argv, capture_output=True, env=baseline_env)

    with_result, events, _, _ = _run_with_event_fd(argv, baseline_env)
    assert with_result.returncode == without.returncode, with_result.stderr
    assert with_result.stdout == without.stdout
    assert with_result.stderr == without.stderr
    assert _progress_lines(events)


def test_982_pubgrub_progress(emerge_binary, fixture_env):
    """`--solver=pubgrub` reports the bridge's own work instead of leaving
    `nodes`/`deps` at 0. The last progress line of a pretend `@world` update
    carries both counters, the line keeps the §5.1 shape, and stdout/stderr
    stay byte-identical to the same run without the event pipe."""
    argv = [
        str(emerge_binary),
        "-p",
        "--solver=pubgrub",
        "-uDN",
        "@world",
    ]
    baseline_env = dict(fixture_env)
    baseline_env.pop("PORTUALE_EVENT_FD", None)
    without = subprocess.run(argv, capture_output=True, env=baseline_env)

    with_result, events, _, _ = _run_with_event_fd(argv, baseline_env)
    assert with_result.returncode == without.returncode, with_result.stderr
    assert with_result.stdout == without.stdout
    assert with_result.stderr == without.stderr

    parsed = _progress_lines(events)
    last = parsed[-1]
    assert last["nodes"] > 0, last
    assert last["deps"] > 0, last


def test_a_real_merge_hides_the_event_fd_and_variable_from_the_phase(
    emerge_binary, fixture_env, tmp_path
):
    """`emerge -1 dev-libs/p977env` really builds and merges a fixture whose
    `src_install` records `env | sort` and `ls -l /proc/self/fd`: the phase
    and the VDB `environment.bz2` never see `PORTUALE_EVENT_FD`, and no copy
    of the event pipe is open in the phase (review item B6). The same run
    still delivers at least one valid progress line."""
    root = tmp_path / "root"
    shutil.copytree(
        FIXTURES_ROOT / "var", root / "var", ignore=fixtures_copytree_ignore()
    )
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env.pop("PORTUALE_EVENT_FD", None)

    result, events, write_end, pipe_target = _run_with_event_fd(
        [str(emerge_binary), "-1", "dev-libs/p977env"], env
    )
    assert result.returncode == 0, result.stderr

    # The phase environment and open-descriptor snapshot, as installed.
    installed = root / "p977"
    phase_env = (installed / "env.txt").read_text()
    leaked = [
        line for line in phase_env.splitlines()
        if line.startswith("PORTUALE_EVENT_FD=")
    ]
    assert not leaked, leaked

    fds = (installed / "fds.txt").read_text()
    open_numbers = set()
    for line in fds.splitlines():
        parts = line.split()
        if "->" in parts:
            number = parts[parts.index("->") - 1]
            if number.isdigit():
                open_numbers.add(int(number))
    assert open_numbers, fds
    assert write_end not in open_numbers, fds
    assert pipe_target not in fds, fds

    # The merged VDB entry persists the phase environment: it must not name
    # the variable either.
    vdb = root / "var/db/pkg/dev-libs/p977env-1.0"
    environment = vdb / "environment.bz2"
    assert environment.is_file(), sorted(p.name for p in vdb.iterdir())
    assert b"PORTUALE_EVENT_FD" not in bz2.decompress(environment.read_bytes())

    assert _progress_lines(events)
