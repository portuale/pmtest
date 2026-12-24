"""Backlog #1211: `--prune` asks the same question of a dependency as
`--depclean` does.

Shape from `emerge -pP dev-lang/rust` on the portuale container (2026-12-24):
`rust-1.98.1` and `rust-1.100.0` are installed, `zed` needs
`|| ( rust-bin:1.98.1 rust:1.98.1 )` with `rust-bin` installed, and many
packages need `>=rust-1.90.0`. Portage 3.0.84 removes `rust-1.98.1`;
portuale kept it for both reasons.

A `||` group is met by one arm, and an atom without a slot by one package,
the highest version.
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario


@pytest.mark.parametrize(
    "depend",
    [
        f"|| ( {CATEGORY}/p1211bin {CATEGORY}/p1211lib:1 )",
        f">={CATEGORY}/p1211lib-1",
    ],
    ids=["satisfied-alternative", "unslotted"],
)
def test_prune_removes_the_older_slot(emerge_binary, tmp_path, depend):
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    _ebuild(repo, "p1211app", "1", "0", depend)
    _ebuild(repo, "p1211bin", "1", "0")
    _ebuild(repo, "p1211lib", "1", "1")
    _ebuild(repo, "p1211lib", "2", "2")
    write_repo_categories(repo)
    _installed(root, "p1211app", "1", "0", depend)
    _installed(root, "p1211bin", "1", "0")
    _installed(root, "p1211lib", "1", "1")
    _installed(root, "p1211lib", "2", "2")
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1211app\n")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--prune", f"{CATEGORY}/p1211lib"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert f"All selected packages: ={CATEGORY}/p1211lib-1" in run.stdout, out
