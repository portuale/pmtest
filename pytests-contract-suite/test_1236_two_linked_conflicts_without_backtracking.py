"""Two linked conflicts give a sound plan at `--backtrack=0`.

`a` needs `x`, `z` and `b`; `b` needs `<x-2`; `x-1` needs `<z-2`. Once `x-1`
wins, `z-2` must give way to `z-1`. portuale settled `x` only and planned
`x-1` with `z-2` and exit 0. The expected list is Portage 3.0.84's on the same
packages (2026-12-24).
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _scenario


@pytest.mark.parametrize("extra", [[], ["--backtrack=0"]], ids=["search", "no-search"])
def test_both_conflicts_are_settled(emerge_binary, tmp_path, extra):
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    p = f"{CATEGORY}/p1236"
    _ebuild(repo, "p1236a", "1", "0", f"{p}x {p}z {p}b")
    _ebuild(repo, "p1236b", "1", "0", f"<{p}x-2")
    _ebuild(repo, "p1236x", "1", "0", f"<{p}z-2")
    _ebuild(repo, "p1236x", "2", "0")
    _ebuild(repo, "p1236z", "1", "0")
    _ebuild(repo, "p1236z", "2", "0")
    write_repo_categories(repo)
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/db/pkg").mkdir(parents=True, exist_ok=True)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", *extra, f"{p}a"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    merged = "".join(line for line in run.stdout.splitlines() if line.startswith("["))
    for name in ("p1236x-1", "p1236z-1", "p1236b-1", "p1236a-1"):
        assert name in merged, out
    assert "p1236z-2" not in merged, out
