"""Backlog #1404: optional-value options consume their value, not a package.

Expected behaviour comes from Portage 3.0.83 `lib/_emerge/main.py`
(`insert_optional_args` and `parse_opts`): `--keep-going`, `--jobs` and
`--root-deps` take `y`, `n` (integers for `--jobs` too) or `rdeps` as a
separate word, and the trailing optional value of a short bundle (`-av n`)
comes from the next word. The same spelling in `EMERGE_DEFAULT_OPTS` takes
the same path. The atlas fixture `g25_optarg` (2026-12-25) shows Portage
accepting these forms; before the fix portuale read the word as an atom.
"""

import os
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
    "option",
    [
        ["--keep-going", "y"],
        ["--keep-going", "n"],
        ["--jobs", "y"],
        ["--jobs", "n"],
        ["--root-deps", "rdeps"],
        ["-av", "n"],
    ],
    ids=["keep-going-y", "keep-going-n", "jobs-y", "jobs-n", "root-deps", "av-n"],
)
def test_the_optional_value_is_not_an_atom(emerge_binary, tmp_path, option):
    env = _env(tmp_path)
    rc, out = _pretend(emerge_binary, env, "--pretend", *option, "dev-libs/a")
    assert rc == 0, out
    assert _has_a_1(out), out
    assert "no ebuilds to satisfy" not in out, out


@pytest.mark.parametrize(
    "defaults",
    [
        "--keep-going y",
        "--keep-going n",
        "--jobs y",
        "--jobs n",
        "--root-deps rdeps",
        "-av n",
    ],
    ids=["keep-going-y", "keep-going-n", "jobs-y", "jobs-n", "root-deps", "av-n"],
)
def test_emerge_default_opts_uses_the_same_parser(emerge_binary, tmp_path, defaults):
    env = dict(_env(tmp_path), EMERGE_DEFAULT_OPTS=defaults)
    rc, out = _pretend(emerge_binary, env, "--pretend", "dev-libs/a")
    assert rc == 0, out
    assert _has_a_1(out), out
    assert "no ebuilds to satisfy" not in out, out


@pytest.mark.parametrize(
    "argv",
    [
        ["--keep-going", "maybe"],
        ["--jobs", "maybe"],
        ["--root-deps", "y"],
    ],
    ids=["keep-going", "jobs", "root-deps"],
)
def test_a_word_outside_the_set_stays_a_package(emerge_binary, tmp_path, argv):
    env = _env(tmp_path)
    rc, out = _pretend(emerge_binary, env, "--pretend", *argv, "dev-libs/a")
    assert rc != 0, out
    assert f'no ebuilds to satisfy "{argv[1]}"' in out, out
