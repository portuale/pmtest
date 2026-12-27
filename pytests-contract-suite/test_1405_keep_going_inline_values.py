"""Backlog #1405: `--keep-going=y` and `=n` are accepted values.

Expected behaviour comes from Portage 3.0.83 `lib/_emerge/main.py`
(`argument_options` gives `--keep-going` the choices `True`, `y`, `n`; the
atlas fixture `g25_eqy`, 2026-12-25, checks the `=y`/`=n` spellings). An
inline spelling outside that set is an argparse invalid choice, not a
"not yet implemented" report.
"""

import subprocess

import pytest

from test_1073_uninstall_rows_are_executed import _ebuild, _scenario


def _env(tmp_path):
    root, env = _scenario(tmp_path)
    _ebuild(tmp_path / "repo", "a", "1")
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


def _pretend(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def _has_a_1(out):
    return any(
        line.startswith("[ebuild") and "dev-libs/a-1" in line
        for line in out.splitlines()
    )


@pytest.mark.parametrize("value", ["y", "n", "True"])
def test_inline_keep_going_value_is_accepted(emerge_binary, tmp_path, value):
    env = _env(tmp_path)
    rc, out = _pretend(
        emerge_binary, env, "--pretend", f"--keep-going={value}", "dev-libs/a"
    )
    assert rc == 0, out
    assert _has_a_1(out), out
    assert "not yet implemented" not in out, out


def test_inline_keep_going_bad_value_is_an_invalid_choice(emerge_binary, tmp_path):
    env = _env(tmp_path)
    rc, out = _pretend(
        emerge_binary, env, "--pretend", "--keep-going=maybe", "dev-libs/a"
    )
    assert rc == 2, out
    assert "invalid choice: 'maybe'" in out, out
    assert "not yet implemented" not in out, out
    assert not _has_a_1(out), out
