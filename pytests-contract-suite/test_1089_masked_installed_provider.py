"""Backlog #1089: an installed provider that `package.mask` hides is replaced
by the best visible version, and the holders bound to its sub-slot are rebuilt.

`lib-1` (SLOT 0/1) and `lib-2` (SLOT 0/2) are in the tree, `lib-2` is
installed and listed in `package.mask`, `app` (installed, in world) is built
against `lib:0/2=`. Portage plans `[ebuild UD] lib-1` and `[ebuild rR] app`;
`--solver=pubgrub` does too, the default solver plans nothing (the built
`:0/2=` atom matches no visible version, so the masked installed one is kept).
Known gap, left open: the test stays a non-strict xfail until it is fixed.
Oracle: Portage 3.0.84 `_slot_operator_trigger_reinstalls` plans
`[ebuild UD] lib-1` and `[ebuild rR] app`. Charter property 1: the end state is
consistent.
"""

import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario

LIB = f"{CATEGORY}/p1089lib"


@pytest.mark.xfail(
    strict=False,
    reason="backlog #1089: the default solver keeps the masked installed provider",
)
def test_masked_installed_provider_is_replaced_and_its_holder_rebuilt(emerge_binary, tmp_path):
    env = _scenario(tmp_path, 1)
    repo, root = tmp_path / "repo", tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    _ebuild(repo, "p1089lib", "1", "0/1")
    _ebuild(repo, "p1089lib", "2", "0/2")
    _ebuild(repo, "p1089app", "1", "0", f"{LIB}:=")
    write_repo_categories(repo)
    _installed(root, "p1089lib", "2", "0/2")
    _installed(root, "p1089app", "1", "0", f"{LIB}:0/2=")
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1089app\n")
    (tmp_path / "cfg/etc/portage/package.mask").write_text(f"={LIB}-2\n")
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--newuse", "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    lib = [r for r in rows if "p1089lib-1" in r]
    app = [r for r in rows if "p1089app-1" in r]
    assert len(lib) == 1 and "UD" in lib[0], out
    assert len(app) == 1 and "rR" in app[0], out
