"""An installed package's blocker counts although another slot of it is merged.

`p1231x:1` is installed and declares `!dev-libs/p1231b`; `p1231x:2` is
installed too. Asking for `p1231b` together with `p1231x:2` reported nothing
and exited 0, because only one slot of `p1231x` was looked at.

The expected block row, naming `p1231x-1`, and the exit status come from
Portage 3.0.84 with `--pretend` on the same temporary roots (2026-12-24).
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario


@pytest.mark.parametrize(
    "extra", [[], [f"{CATEGORY}/p1231x:2"]], ids=["blocked-only", "with-other-slot"]
)
def test_the_installed_blocker_is_reported(emerge_binary, tmp_path, extra):
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    block = f"!{CATEGORY}/p1231b"
    _ebuild(repo, "p1231b", "1", "0")
    _ebuild(repo, "p1231x", "1", "1", block)
    _ebuild(repo, "p1231x", "2", "2")
    write_repo_categories(repo)
    _installed(root, "p1231x", "1", "1", block)
    _installed(root, "p1231x", "2", "2")
    (root / "var/lib/portage/world").write_text(
        f"{CATEGORY}/p1231x:1\n{CATEGORY}/p1231x:2\n"
    )
    run = subprocess.run(
        [str(emerge_binary), "--pretend", f"{CATEGORY}/p1231b", *extra],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert f'soft blocking {CATEGORY}/p1231x-1)' in run.stdout, out
