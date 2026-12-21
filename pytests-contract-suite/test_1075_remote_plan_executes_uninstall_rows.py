"""Backlog #1075: the remote binary plan (`mrg --remote-hostname`) executes its
`[uninstall]` rows.

`remote::run_remote_plan` skipped every `[uninstall]` row, so a remote merge
left a soft-blocked or orphaned package installed on the client beside the
package that blocks it (the #1073 defect, on the remote path). The scenarios
reuse #1073's tree over the local transport: the client ROOT is a real
temporary root, the binary package of the blocker owner is built into PKGDIR.
The oracle is the on-disk state of the client root.
"""

import subprocess

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)


def _remote_update(mrg_binary, env, tmp_path, root, cfg):
    return subprocess.run(
        [
            str(mrg_binary), "--getbinpkgonly", "--update", "--deep",
            "--verbose",
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{cfg}",
            "@world",
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )


def _install(emerge_binary, env, pfs):
    rc, out = _emerge(
        emerge_binary, env, "--oneshot", *(f"={CATEGORY}/{pf}" for pf in pfs)
    )
    assert rc == 0, out


def test_a_soft_blocked_package_is_unmerged_by_the_remote_plan(
    emerge_binary, mrg_binary, tmp_path
):
    """`p1073qt-2` blocks `<p1073sens-2`: the remote plan prints `[uninstall]`
    for `p1073sens-1` and, after the run, it is gone while `p1073qt-2` is
    installed (charter property 1)."""
    root, env = _scenario(tmp_path)
    _install(emerge_binary, env, ["p1073qt-1", "p1073sens-1"])
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073qt\n")
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
        f"={CATEGORY}/p1073qt-2",
    )
    assert rc == 0, out
    cfg = tmp_path / "cfg"
    run = _remote_update(mrg_binary, env, tmp_path, root, cfg)
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert any(
        l.startswith("[") and "uninstall" in l and "p1073sens-1" in l
        for l in out.splitlines()
    ), out
    assert _installed(root, "p1073qt-2"), out
    assert not _installed(root, "p1073qt-1"), out
    assert not _installed(root, "p1073sens-1"), out
    assert not (root / "usr/share/p1073sens/v").exists(), out
    assert (root / "usr/share/p1073qt/v").read_text().strip() == "2", out
    assert ">>> Remote unmerged dev-libs/p1073sens-1" in out, out


def test_a_removable_orphan_and_what_it_held_are_unmerged_by_the_remote_plan(
    emerge_binary, mrg_binary, tmp_path
):
    """The #1069 shape over the remote plan: `p1073meta-2` replaces
    `p1073meta-1`, so `p1073old-1` is an orphan, and `p1073qt-2` blocks
    `p1073sens-1`, which only `p1073old-1` needed. Both are unmerged on the
    client, the consumer first."""
    root, env = _scenario(tmp_path)
    _install(
        emerge_binary, env,
        ["p1073qt-1", "p1073sens-1", "p1073old-1", "p1073meta-1"],
    )
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073meta\n")
    for pf in ("p1073qt-2", "p1073meta-2"):
        rc, out = _emerge(
            emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
            f"={CATEGORY}/{pf}",
        )
        assert rc == 0, out
    run = _remote_update(mrg_binary, env, tmp_path, root, tmp_path / "cfg")
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    for pf in ("p1073qt-2", "p1073meta-2"):
        assert _installed(root, pf), out
    for pf in ("p1073old-1", "p1073sens-1", "p1073qt-1", "p1073meta-1"):
        assert not _installed(root, pf), out
    unmerged = [
        line for line in out.splitlines() if line.startswith(">>> Remote unmerged")
    ]
    old = next((i for i, l in enumerate(unmerged) if "p1073old-1" in l), None)
    sens = next((i for i, l in enumerate(unmerged) if "p1073sens-1" in l), None)
    assert old is not None and sens is not None and old < sens, out
