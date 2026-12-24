"""An upgrade does not leave an installed `||` dependency unmet.

`y` is installed and needs `|| ( <lib-2 z )`; `z` is not installed. `-u lib`
planned `lib-2` alone, which leaves `y` with no satisfied arm. The plan now
merges `z` too: an arm on another package does not hold an upgrade back (owner
decision 2026-12-24). Portage 3.0.84 keeps `lib-1` instead.
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize("with_x", [True, False], ids=["slot-op-consumer", "alone"])
def test_the_other_arm_is_merged(emerge_binary, tmp_path, with_x, solver):
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    need = f"|| ( <{CATEGORY}/p1232lib-2 {CATEGORY}/p1232z )"
    _ebuild(repo, "p1232lib", "1", "0/1")
    _ebuild(repo, "p1232lib", "2", "0/2")
    _ebuild(repo, "p1232y", "1", "0", need)
    _ebuild(repo, "p1232z", "1", "0")
    _installed(root, "p1232lib", "1", "0/1")
    _installed(root, "p1232y", "1", "0", need)
    world = [f"{CATEGORY}/p1232y"]
    if with_x:
        _ebuild(repo, "p1232x", "1", "0", f"{CATEGORY}/p1232lib:=")
        _installed(root, "p1232x", "1", "0", f"{CATEGORY}/p1232lib:0/1=")
        world.append(f"{CATEGORY}/p1232x")
    write_repo_categories(repo)
    (root / "var/lib/portage/world").write_text("".join(f"{a}\n" for a in world))
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *solver, "--update", f"{CATEGORY}/p1232lib"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    merged = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    for name in ("p1232lib-2", "p1232z-1"):
        assert name in merged, out
    # pubgrub leaves `y` as it is: installing `z` already meets its recorded dep.
    if not solver:
        assert "p1232y-1" in merged, out
