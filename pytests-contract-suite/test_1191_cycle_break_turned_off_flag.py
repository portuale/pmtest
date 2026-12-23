"""Backlog #1191: `--cycle-break` and a flag whose turning off needs more.

The transient build only drops dependencies. When the USE change that breaks
the cycle turns a flag off and that needs a new dependency (`!flag? ( dep )`)
or a new USE dependency (`dep[flag=]`), the transient package would be built
without it, so the change must not be used. A `dep[flag?]` that only weakens
asks for nothing new and still breaks the cycle.

Portage 3.0.84 has the defect (`LLM/portage-quirks.md`), so the oracle is the
merge list and the on-disk state, not Portage's output.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"


def _bare_root(tmp_path):
    root = tmp_path / "root"
    portage_dir = root / "var/lib/portage"
    portage_dir.mkdir(parents=True)
    (portage_dir / "world").write_text("")
    return root


def _emerge(emerge_binary, root, tmp_path, *args):
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(FIXTURES_ROOT)
    env["ROOT"] = str(root)
    # One root, declared as the running one.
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


def _merge_rows(out):
    """The package of each `[ebuild ...]` row, in merge order."""
    return [
        line.split("] ", 1)[1].split()[0].split("::")[0]
        for line in out.splitlines()
        if line.startswith("[ebuild")
    ]


def _installed(root):
    vdb = root / "var/db/pkg"
    return sorted(str(p.relative_to(vdb)) for p in vdb.glob("*/*"))


def _use(root, name):
    return (root / "usr/share" / name / "use.txt").read_text().split()


@pytest.mark.parametrize("name", ["p1191neg", "p1191eq"])
def test_turned_off_flag_that_adds_a_requirement_is_not_cycle_broken(
    emerge_binary, tmp_path, name
):
    """The USE change is suggested to the user instead, or the cycle is
    reported; nothing is built twice and nothing merges."""
    root = _bare_root(tmp_path)
    atom = f"dev-libs/{name}hb"
    for args in (["-pv"], []):
        rc, out = _emerge(emerge_binary, root, tmp_path, *args, atom)
        assert rc == 1, out
        assert f">=dev-libs/{name}-1 -hb" in out, out
        assert "temporary build" not in out, out
        rc, out = _emerge(
            emerge_binary, root, tmp_path, "--autounmask=n", *args, atom
        )
        assert rc == 1, out
        assert "circular dependencies" in out, out
        assert "temporary build" not in out, out
    assert _installed(root) == [], out

    # Following the suggestion installs the library before the package.
    rc, out = _emerge(emerge_binary, root, tmp_path, "--autounmask-continue", atom)
    assert rc == 0, out
    built = re.findall(r">>> Emerging \(\d+ of \d+\) ([^:\s]+)", out)
    assert built.index("dev-libs/p1191tls-1") < built.index(f"dev-libs/{name}-1"), out


def test_weakened_use_dependency_still_breaks_the_cycle(emerge_binary, tmp_path):
    root = _bare_root(tmp_path)
    rc, out = _emerge(emerge_binary, root, tmp_path, "-pv", "dev-libs/p1191opthb")
    assert rc == 0, out
    assert _merge_rows(out) == [
        "dev-libs/p1191tls-1",
        "dev-libs/p1191opt-1",
        "dev-libs/p1191opthb-1",
        "dev-libs/p1191opt-1",
    ], out

    # The library has `hb` too, so merge it before the marker exists.
    rc, out = _emerge(emerge_binary, root, tmp_path, "-1", "dev-libs/p1191tls")
    assert rc == 0, out
    (root / ".p1191-die-with-hb").write_text("")
    rc, out = _emerge(emerge_binary, root, tmp_path, "dev-libs/p1191opthb")
    assert rc != 0, out
    assert _use(root, "p1191opt") == ["-hb"], out

    (root / ".p1191-die-with-hb").unlink()
    rc, out = _emerge(emerge_binary, root, tmp_path, "--resume")
    assert rc == 0, out
    assert _use(root, "p1191opt") == ["hb"]
    assert _installed(root) == [
        "dev-libs/p1191opt-1",
        "dev-libs/p1191opthb-1",
        "dev-libs/p1191tls-1",
    ]
