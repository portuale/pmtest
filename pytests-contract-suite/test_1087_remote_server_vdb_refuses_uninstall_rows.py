"""Backlog #1087: a remote merge with `--remote-vdb=server:` refuses a plan
that holds an `[uninstall]` row.

That placement keeps no client vdb, so the unmerge cannot run; the run used to
merge the blocker and leave the blocked package installed beside it. The plan
is now refused up front: exit non-zero, nothing merged, the message names the
package and the way out. The scenario is #1075's, over the local transport.
"""

import shutil
import subprocess

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)


def test_server_vdb_placement_refuses_a_plan_with_an_uninstall_row(
    emerge_binary, mrg_binary, tmp_path
):
    root, env = _scenario(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--oneshot",
        f"={CATEGORY}/p1073qt-1", f"={CATEGORY}/p1073sens-1",
    )
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073qt\n")
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
        f"={CATEGORY}/p1073qt-2",
    )
    assert rc == 0, out
    # The server-side vdb is what the plan is resolved against.
    shutil.copytree(root / "var/db/pkg", tmp_path / "svdb", symlinks=True)
    run = subprocess.run(
        [
            str(mrg_binary), "--getbinpkgonly", "--update", "--deep",
            "--verbose",
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{tmp_path / 'cfg'}",
            "--remote-vdb", f"server:{tmp_path / 'svdb'}",
            "@world",
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    out = run.stdout + run.stderr
    assert run.returncode != 0, out
    assert "p1073sens-1" in run.stderr and "--remote-vdb=client:" in run.stderr, out
    assert "left installed" not in out, out
    assert _installed(root, "p1073qt-1"), out
    assert not _installed(root, "p1073qt-2"), out
    assert _installed(root, "p1073sens-1"), out
