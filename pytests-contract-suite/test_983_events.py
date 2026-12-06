"""Contract tests for the structured events of #983 (plan 02.982 Task 9).

With `PORTUALE_EVENT_FD` naming an inherited descriptor, `emerge` writes the
rest of ponte's §5 stream beside its text output: `plan`, `pkg_start`,
`phase`, `elog`, `pkg_done`, `prompt` and `news`. The pipe is a side channel:
stdout and stderr of a run with the variable are byte-identical to the same
run without it, and a real merge's two `elog` messages surface with their
exact text.

The event lines, their field order and their vocabulary come from the plan's
"Event lines (exact)" block, not from Portage. The pipe helpers keep the
#977 shape: `pass_fds`, `PORTUALE_EVENT_FD`, the write end held open until the
child exits, then the read end drained to EOF.
"""

import fcntl
import json
import os
import pty
import re
import shutil
import subprocess
from pathlib import Path

from conftest import fixtures_copytree_ignore

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"
CPV = "dev-libs/p983elog-1.0"


def _event_pipe():
    """A pipe whose write end sits at a high descriptor.

    Keeping it far above the descriptors a child opens for itself means "this
    number is the event pipe", never a descriptor that a phase helper grabbed.
    The #977 test uses the same shape.
    """
    read_end, write_end = os.pipe()
    high = fcntl.fcntl(write_end, fcntl.F_DUPFD, 100)
    os.close(write_end)
    return read_end, high


def _read_events(read_end, write_end):
    """Closes the write end and drains the read end to EOF."""
    os.close(write_end)
    with os.fdopen(read_end, "rb") as stream:
        return stream.read()


def _run_with_event_fd(argv, env, stdin=None, timeout=600):
    """Runs `argv` with the pipe's write end as `PORTUALE_EVENT_FD`.

    The #977 shape: the parent keeps the write end open until the child exits,
    then closes it and drains the read end. Returns the completed process and
    the bytes the child wrote to the pipe.
    """
    read_end, write_end = _event_pipe()
    child_env = dict(env)
    child_env["PORTUALE_EVENT_FD"] = str(write_end)
    try:
        result = subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            env=child_env,
            pass_fds=(write_end,),
            timeout=timeout,
        )
    finally:
        events = _read_events(read_end, write_end)
    return result, events


def _run_with_pty_stdin(argv, env, answer, with_event_fd=False, timeout=600):
    """Runs `argv` with stdin on a pty, optionally with the event pipe.

    `--ask` reads stdin without a TTY gate in portuale, but Portage's own gate
    (and the suite's pinned wording) require a terminal, so the prompt tests
    provide one on stdin only; stdout/stderr stay pipes, keeping the output
    comparable byte for byte. Returns the completed process and the events
    (empty without `with_event_fd`).
    """
    child_env = dict(env)
    child_env.pop("PORTUALE_EVENT_FD", None)
    read_end = write_end = None
    if with_event_fd:
        read_end, write_end = _event_pipe()
        child_env["PORTUALE_EVENT_FD"] = str(write_end)

    master, slave = pty.openpty()
    process = subprocess.Popen(
        argv,
        stdin=slave,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_env,
        pass_fds=(write_end,) if with_event_fd else (),
    )
    os.close(slave)
    try:
        os.write(master, answer)
        stdout, stderr = process.communicate(timeout=timeout)
    finally:
        os.close(master)
        events = _read_events(read_end, write_end) if with_event_fd else b""
    return (
        subprocess.CompletedProcess(argv, process.returncode, stdout, stderr),
        events,
    )


def _event_lines(raw):
    """Parses every non-blank line; each must be one JSON object with an
    `ev` string (the plan line is tens of KiB, still one line)."""
    lines = [line for line in raw.decode("utf-8").splitlines() if line.strip()]
    assert lines, "the event pipe received no line"
    parsed = []
    for line in lines:
        event = json.loads(line)
        assert isinstance(event, dict), event
        assert isinstance(event.get("ev"), str), event
        parsed.append(event)
    return parsed


def _fresh_root(tmp_path, name="root"):
    """A scratch ROOT holding the fixture VDB, with runtime state stripped.

    `mtimedb` is runtime state: a stale one in the shared fixture tree would
    ride along and change the global-updates output these runs compare.
    """
    root = tmp_path / name
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(
        FIXTURES_ROOT / "var",
        root / "var",
        ignore=fixtures_copytree_ignore("mtimedb"),
    )
    shutil.rmtree(tmp_path / "portage-tmpdir", ignore_errors=True)
    shutil.rmtree(tmp_path / "pkgdir", ignore_errors=True)
    return root


def _fixture_env(root, tmp_path, **overrides):
    env = dict(os.environ)
    env.pop("PORTUALE_EVENT_FD", None)
    env["PORTAGE_CONFIGROOT"] = str(FIXTURES_ROOT)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["DISTDIR"] = str(FIXTURES_ROOT / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env.update(overrides)
    return env


def _pkg_events(parsed, ev):
    return [event for event in parsed if event["ev"] == ev]


def test_983_merge_event_sequence(emerge_binary, tmp_path):
    """A real `emerge -1 dev-libs/p983elog` writes the §5 stream in order:
    the `plan` before any package event, one `pkg_start` with `n=1, of=1`,
    at least one `phase`, the two `pkg_postinst` messages as `elog` lines
    with their exact text, and a last `pkg_done` with `ok=true`. stdout and
    stderr stay byte-identical to the same run without the pipe."""
    argv = [str(emerge_binary), "-1", "dev-libs/p983elog"]

    root = _fresh_root(tmp_path, "root")
    baseline_env = _fixture_env(root, tmp_path)
    without = subprocess.run(argv, capture_output=True, env=baseline_env)
    assert without.returncode == 0, without.stderr

    root = _fresh_root(tmp_path, "root")
    with_result, events = _run_with_event_fd(argv, _fixture_env(root, tmp_path))
    assert with_result.returncode == 0, with_result.stderr
    assert with_result.stdout == without.stdout
    assert with_result.stderr == without.stderr

    parsed = _event_lines(events)

    # `progress` belongs to #977 and can precede the plan; the first #983
    # event of the run is the plan.
    non_progress = [event for event in parsed if event["ev"] != "progress"]
    assert non_progress[0]["ev"] == "plan", non_progress[0]
    plan = non_progress[0]
    assert plan["entries"], plan
    assert plan["entries"][0]["package"] == "p983elog", plan["entries"][0]

    starts = _pkg_events(parsed, "pkg_start")
    assert len(starts) == 1, starts
    assert starts[0]["n"] == 1 and starts[0]["of"] == 1, starts[0]
    assert starts[0]["cpv"] == CPV, starts[0]
    assert starts[0]["kind"] == "source", starts[0]

    phases = _pkg_events(parsed, "phase")
    assert phases, "the merge emitted no phase event"
    assert all(event["cpv"] == CPV for event in phases), phases

    elogs = _pkg_events(parsed, "elog")
    assert [(event["cpv"], event["level"], event["msg"]) for event in elogs] == [
        (CPV, "log", "hello 983"),
        (CPV, "warn", 'careful "983"'),
    ], elogs

    done = _pkg_events(parsed, "pkg_done")
    assert len(done) == 1, done
    assert done[0]["cpv"] == CPV, done[0]
    assert done[0]["ok"] is True, done[0]
    assert isinstance(done[0]["duration_ms"], int), done[0]
    assert done[0]["duration_ms"] >= 0, done[0]
    # The #993 merge/unmerge boundary events may follow the last package
    # event: a same-slot replace closes the replaced instance after it.
    without_brackets = [
        event for event in parsed if event["ev"] not in ("merge_start", "merge_done")
    ]
    assert without_brackets[-1] is done[0], without_brackets[-1]


def test_983_prompt_event_before_reading(emerge_binary, tmp_path):
    """`emerge --ask` answers `n` on stdin: exactly one `prompt` line (id
    `"1"`, the question and the two choices) appears before stdin is read,
    and the decline's rc (130) and output are unchanged from the run
    without the pipe."""
    argv = [str(emerge_binary), "--ask", "dev-libs/p983elog"]

    root = _fresh_root(tmp_path, "root")
    without, _ = _run_with_pty_stdin(argv, _fixture_env(root, tmp_path), b"n\n")
    assert without.returncode == 130, without.stdout + without.stderr

    root = _fresh_root(tmp_path, "root")
    with_result, events = _run_with_pty_stdin(
        argv, _fixture_env(root, tmp_path), b"n\n", with_event_fd=True
    )
    assert with_result.returncode == without.returncode
    assert with_result.stdout == without.stdout
    assert with_result.stderr == without.stderr

    prompts = _pkg_events(_event_lines(events), "prompt")
    assert len(prompts) == 1, prompts
    prompt = prompts[0]
    assert prompt["id"] == "1", prompt
    assert prompt["question"] == "Would you like to merge these packages?", prompt
    assert prompt["choices"] == ["Yes", "No"], prompt


def test_983_news_event(emerge_binary, tmp_path):
    """The fixture root with unread news (the one the existing news tests
    use, `FEATURES=news` opted in) writes one `news` event whose count is
    the sum of the counts the printed `IMPORTANT:` block reports. The
    fixture testrepo carries five relevant items."""
    root = _fresh_root(tmp_path, "root-news")
    env = _fixture_env(
        root,
        tmp_path,
        FEATURES="news",
        PORTAGE_RUNNING_ROOT=str(FIXTURES_ROOT),
    )
    result, events = _run_with_event_fd(
        [str(emerge_binary), "--pretend", "dev-libs/packagepkg"], env
    )
    assert result.returncode == 0, result.stderr

    printed = re.findall(
        r"(\d+) news items need reading for repository '([^']+)'",
        result.stdout.decode(),
    )
    assert printed, result.stdout.decode()
    per_repo = {repo: int(count) for count, repo in printed}
    assert per_repo["testrepo"] == 5, printed

    news = _pkg_events(_event_lines(events), "news")
    assert len(news) == 1, news
    assert news[0]["unread"] == sum(per_repo.values()), news[0]


def test_983_parallel_build_events_pair_up(emerge_binary, tmp_path):
    """`--jobs 4 dev-libs/p983elog dev-libs/p977env` starts both independent
    packages and pairs every `pkg_done` with an earlier `pkg_start` of the
    same cpv and every `pkg_start` with a later `pkg_done`; the two cpv
    multisets are equal and every line parses."""
    root = _fresh_root(tmp_path, "root-parallel")
    result, events = _run_with_event_fd(
        [
            str(emerge_binary),
            "-1",
            "--jobs",
            "4",
            "dev-libs/p983elog",
            "dev-libs/p977env",
        ],
        _fixture_env(root, tmp_path),
    )
    assert result.returncode == 0, result.stderr

    parsed = _event_lines(events)
    starts = [
        (index, event["cpv"])
        for index, event in enumerate(parsed)
        if event["ev"] == "pkg_start"
    ]
    dones = [
        (index, event["cpv"])
        for index, event in enumerate(parsed)
        if event["ev"] == "pkg_done"
    ]
    assert {cpv for _, cpv in starts} == {
        "dev-libs/p983elog-1.0",
        "dev-libs/p977env-1.0",
    }, starts
    assert sorted(cpv for _, cpv in starts) == sorted(cpv for _, cpv in dones), (
        starts,
        dones,
    )
    for done_index, cpv in dones:
        assert any(
            start_index < done_index and start_cpv == cpv
            for start_index, start_cpv in starts
        ), (cpv, starts, dones)
    for start_index, cpv in starts:
        assert any(
            done_index > start_index and done_cpv == cpv
            for done_index, done_cpv in dones
        ), (cpv, starts, dones)


def _plan_lines(raw):
    """The `plan` events among the raw event bytes; an empty pipe is fine."""
    return [
        event
        for event in (
            json.loads(line)
            for line in raw.decode("utf-8").splitlines()
            if line.strip()
        )
        if event.get("ev") == "plan"
    ]


def test_1008_json_run_emits_the_plan_event(emerge_binary, tmp_path):
    """`emerge -p --json` is a plan consumer too: exactly one `plan` event,
    equal to the `entries` array on stdout. A `--fetchonly --json` list is
    not a plan to merge and emits none, as in the text path."""
    argv = [str(emerge_binary), "-p", "--json", "dev-libs/p983elog"]

    root = _fresh_root(tmp_path, "root")
    result, events = _run_with_event_fd(argv, _fixture_env(root, tmp_path))
    assert result.returncode == 0, result.stderr
    plans = _plan_lines(events)
    assert len(plans) == 1, plans
    json_lines = [
        line
        for line in result.stdout.decode("utf-8").splitlines()
        if line.startswith("{")
    ]
    assert len(json_lines) == 1, result.stdout
    document = json.loads(json_lines[0])
    assert plans[0]["entries"] == document["entries"], (plans[0], document)
    assert plans[0]["entries"][0]["package"] == "p983elog", plans[0]

    root = _fresh_root(tmp_path, "root-fetchonly")
    result, events = _run_with_event_fd(
        [*argv[:2], "--fetchonly", *argv[2:]], _fixture_env(root, tmp_path)
    )
    assert result.returncode == 0, result.stderr
    assert _plan_lines(events) == [], events
