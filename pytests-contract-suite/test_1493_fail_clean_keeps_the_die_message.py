"""Backlog #1493: FEATURES=fail-clean must not lose the failure's elog.

`fail-clean` removes `${T}`, `logging/` included, so the messages of a failed
build have to reach elog first (Portage: `_emerge/EbuildPhase.py`,
`_fail_clean`).  With `--jobs` the live output is in the build log only, so
the `Messages for package` block is where the user reads why it failed.
"""

from test_1073_uninstall_rows_are_executed import _emerge
from test_1398_failed_build_lets_running_builds_finish import BAD, GOOD, _setup


def test_die_message_survives_fail_clean(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    env = dict(env, FEATURES=f"{env.get('FEATURES', '')} fail-clean".strip())
    rc, out = _emerge(emerge_binary, env, "--jobs=2", "--keep-going", GOOD, BAD)
    assert rc == 1, out
    assert "Messages for package dev-libs/p1398bad-1" in out, out
    assert "ERROR: dev-libs/p1398bad-1" in out, out
    assert out.count("Messages for package dev-libs/p1398bad-1") == 1, out
