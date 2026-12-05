"""The deterministic switch changes only the resolution-time value (#989).

The oracle is the owner decision of 2026-12-04, not Portage: with
`PORTUALE_DETERMINISTIC=1` the timing line prints the fixed `0.00`, and
without it the run prints the measured seconds -- on a terminal or not, so
a piped run is a valid witness. The two outputs are otherwise identical.

`conftest.py` defaults the switch on for every run the suite starts, so the
default-mode run removes it from the env explicitly.
"""

import os
import re
import subprocess

import pytest

TIMING = re.compile(r"took \d+\.\d\d s")


def _emerge_p_newpkg(emerge_binary, fixture_env, deterministic):
    """`emerge -p dev-libs/newpkg` over the fixture tree, stdout a pipe.

    `dev-libs/newpkg` is the one-row plan many existing pins use, so a
    non-empty merge list is guaranteed and the timing line has a
    `backtrack: 0/20` suffix. `NOCOLOR=yes` keeps the value the only
    difference between the two runs."""
    env = dict(fixture_env)
    env["NOCOLOR"] = "yes"
    if deterministic:
        env["PORTUALE_DETERMINISTIC"] = "1"
    else:
        env.pop("PORTUALE_DETERMINISTIC", None)
    return subprocess.run(
        [str(emerge_binary), "-p", "dev-libs/newpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.mark.xfail(strict=True, reason="#989 fix pending")
def test_modes_differ_only_in_the_value(emerge_binary, fixture_env):
    """The owner decision of 2026-12-04 is that the two modes differ only
    in the timing value: normalising `took N.NN s` makes the outputs equal,
    and the deterministic run's value is exactly `0.00`. Portage is not the
    oracle here -- it has no such switch."""
    deterministic = _emerge_p_newpkg(emerge_binary, fixture_env, True)
    default = _emerge_p_newpkg(emerge_binary, fixture_env, False)
    assert deterministic.returncode == default.returncode == 0, (
        deterministic.stderr,
        default.stderr,
    )
    assert "[ebuild  N     ] dev-libs/newpkg-1.0" in deterministic.stdout
    assert TIMING.sub("took <T> s", deterministic.stdout) == TIMING.sub(
        "took <T> s", default.stdout
    ), (deterministic.stdout, default.stdout)
    value = TIMING.search(deterministic.stdout)
    assert value is not None, deterministic.stdout
    assert value.group(0) == "took 0.00 s"


@pytest.mark.xfail(strict=True, reason="#989 fix pending")
def test_default_mode_prints_a_value(emerge_binary, fixture_env):
    """Without the switch the piped run prints the measured seconds; the
    owner decision of 2026-12-04 makes `0.00` the deterministic value only,
    not the default."""
    default = _emerge_p_newpkg(emerge_binary, fixture_env, False)
    assert default.returncode == 0, default.stderr
    assert re.search(
        r"Dependency resolution took \d+\.\d\d s", default.stdout
    ), default.stdout
