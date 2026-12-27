"""Backlog #1406: unique long-option abbreviations and `-D2` are accepted.

Expected behaviour comes from Portage 3.0.83 `lib/_emerge/main.py`
(`argparse` with default `allow_abbrev` accepts a unique long-option prefix;
`insert_optional_args` reads the attached short value of `-D2` as the
non-negative integer 2). The atlas fixture `g25_args` (2026-12-25) shows
Portage accepting `--pret`, `--onesh` and `-D2`. An ambiguous or unknown
abbreviation is refused.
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


@pytest.mark.parametrize(
    "argv",
    [
        ["--pret", "dev-libs/a"],
        ["--pret", "--onesh", "dev-libs/a"],
        ["--pret", "--dee=2", "dev-libs/a"],
        ["--pret", "--dee", "2", "dev-libs/a"],
        ["--pretend", "-D2", "dev-libs/a"],
    ],
    ids=["pret", "pret-onesh", "dee-inline", "dee-separate", "D2"],
)
def test_unique_abbreviation_and_D2_are_accepted(emerge_binary, tmp_path, argv):
    env = _env(tmp_path)
    rc, out = _pretend(emerge_binary, env, *argv)
    assert rc == 0, out
    assert _has_a_1(out), out
    assert "unrecognized arguments" not in out, out


@pytest.mark.parametrize(
    "abbreviation",
    ["--pre", "--verb"],
    ids=["pre-matches-prefix-and-pretend", "verb-matches-verboses"],
)
def test_ambiguous_abbreviation_is_refused(emerge_binary, tmp_path, abbreviation):
    env = _env(tmp_path)
    rc, out = _pretend(emerge_binary, env, abbreviation, "dev-libs/a")
    assert rc == 2, out
    assert abbreviation in out, out
    assert not _has_a_1(out), out


def test_exact_long_options_still_work(emerge_binary, tmp_path):
    env = _env(tmp_path)
    rc, out = _pretend(
        emerge_binary, env, "--pretend", "--deep", "2", "--oneshot", "dev-libs/a"
    )
    assert rc == 0, out
    assert _has_a_1(out), out
