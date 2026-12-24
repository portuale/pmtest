"""`--autounmask` asks for `**` when no keyword of the arch exists.

With `KEYWORDS=""` or `-*` portuale proposed nothing, planned the package and
exited 0; with only another arch it proposed that arch. Portage 3.0.84
proposes `=cat/pkg-1 **` and exits 1 (2026-12-24).
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _scenario


@pytest.mark.parametrize("keywords", ["", "-*", "mips"], ids=["empty", "minus-star", "other-arch"])
def test_the_double_star_is_proposed(emerge_binary, tmp_path, keywords):
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    _ebuild(repo, "p1250", "1", "0", keywords=keywords)
    write_repo_categories(repo)
    (root / "var/db/pkg").mkdir(parents=True)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--autounmask", f"{CATEGORY}/p1250"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert f"={CATEGORY}/p1250-1 **" in out, out
