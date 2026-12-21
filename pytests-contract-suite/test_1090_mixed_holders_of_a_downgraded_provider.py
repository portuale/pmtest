"""Backlog #1090: under `--update` a provider downgraded for another reason
still rebuilds the holders of its old sub-slot.

Shape from the `kde-plasma/kup` / `dev-libs/libgit2` run on the portuale
container (2026-12-21): `lib-1` (SLOT 0/1) and `lib-2` (SLOT 0/2) are in the
tree and `lib-2` is installed. `tool` (not installed, in world) needs
`<lib-2:=`, which forces `lib` down to `lib-1`. `app` (installed) needs
`lib:=`, built against `lib:0/2=`: it keeps a dangling binding once `lib` is at
`0/1`, so the plan must rebuild it. The pin-forced shape (a holder bound to the
new sub-slot) is the Rust unit test
`slot_operator_rebuild_scan_treats_a_pin_forced_downgrade_as_a_missed_update`.
Oracle: Portage 3.0.84 `_slot_operator_trigger_reinstalls` plans
`[ebuild UD] lib-1` and `[ebuild rR] app`. Charter property 1: the end state is
consistent.
"""

import shutil
import subprocess

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario

LIB = f"{CATEGORY}/p1090lib"


def test_downgrade_rebuilds_the_holder_of_the_old_sub_slot(emerge_binary, tmp_path):
    env = _scenario(tmp_path, 1)
    repo, root = tmp_path / "repo", tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    _ebuild(repo, "p1090lib", "1", "0/1")
    _ebuild(repo, "p1090lib", "2", "0/2")
    _ebuild(repo, "p1090app", "1", "0", f"{LIB}:=")
    _ebuild(repo, "p1090tool", "1", "0", f"<{LIB}-2:=")
    _ebuild(repo, "p1090pin", "1", "0", f"{LIB}:=")
    write_repo_categories(repo)
    _installed(root, "p1090lib", "2", "0/2")
    _installed(root, "p1090app", "1", "0", f"{LIB}:0/2=")
    _installed(root, "p1090pin", "1", "0", f"{LIB}:0/1=")
    (root / "var/lib/portage/world").write_text(
        f"{CATEGORY}/p1090app\n{CATEGORY}/p1090tool\n"
    )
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
    lib = [r for r in rows if "p1090lib-1" in r]
    app = [r for r in rows if "p1090app-1" in r]
    assert len(lib) == 1 and "UD" in lib[0], out
    assert len(app) == 1 and "rR" in app[0], out
