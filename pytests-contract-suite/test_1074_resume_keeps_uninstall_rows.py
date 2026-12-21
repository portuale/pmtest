"""Backlog #1074: `emerge --resume` keeps the `[uninstall]` rows of the
interrupted plan.

`p1073qt-2` blocks `<p1073sens-2` (the #1073 scenario), so the plan is: merge
`p1073qt-2`, then `[uninstall] p1073sens-1`. The first run fails in the setup
phase of `p1073qt-2` (a gate file is missing), so it stops before the
uninstall row and saves the resume list. That list holds merge rows only and
`--resume` rebuilds the plan from it without computing blockers: once the gate
exists the resumed run merges `p1073qt-2` and ends with `p1073sens-1` still
installed beside it (charter property 1: no installed package is blocked by
another one).

Oracle: Portage 3.0.84 `Scheduler._save_resume_list` also saves merge rows
only, but `depgraph._resume_depgraph` calls `_create_graph` and `altlist()`
again, which recompute the blocker uninstalls, so Portage's resumed run
unmerges `p1073sens-1`. Portuale keeps the merge rows only too and computes
the removals again on `--resume`, from the tree and the vdb as they are then:
a blocker that left the tree between the failure and the resume removes
nothing, and one that entered it removes its target.
"""

import hashlib

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _rows,
    _scenario,
)


def _gate_qt2(repo, gate):
    """Make `p1073qt-2`'s `pkg_setup` die while `gate` is absent."""
    ebuild = repo / CATEGORY / "p1073qt" / "p1073qt-2.ebuild"
    ebuild.write_text(
        ebuild.read_text() + f'pkg_setup() {{ [[ -e "{gate}" ]] || die "gate"; }}\n'
    )
    cache = repo / "metadata/md5-cache" / CATEGORY / "p1073qt-2"
    lines = [
        l for l in cache.read_text().splitlines()
        if not l.startswith(("_md5_=", "DEFINED_PHASES="))
    ]
    lines.append("DEFINED_PHASES=install setup")
    lines.append(f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}")
    cache.write_text("\n".join(sorted(lines)) + "\n")


def test_resume_unmerges_the_blocked_package(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--oneshot",
        f"={CATEGORY}/p1073qt-1", f"={CATEGORY}/p1073sens-1",
    )
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073qt\n")
    gate = tmp_path / "gate"
    _gate_qt2(tmp_path / "repo", gate)

    rc, plan = _emerge(
        emerge_binary, env, "--pretend", "--verbose", "--update", "--deep", "@world"
    )
    assert rc == 0, plan
    assert any("uninstall" in r and "p1073sens-1" in r for r in _rows(plan)), plan

    rc, out = _emerge(emerge_binary, env, "--verbose", "--update", "--deep", "@world")
    assert rc != 0, out
    assert _installed(root, "p1073sens-1"), out

    gate.write_text("")
    # The tree is as it was: the recomputed removal is the planned one, so the
    # resume says nothing about a difference.
    rc, out = _emerge(emerge_binary, env, "--resume", "--pretend")
    assert rc == 0, out
    assert "original plan" not in out and "Now also removing" not in out, out
    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert "original plan" not in out and "Now also removing" not in out, out
    assert _installed(root, "p1073qt-2"), out
    assert not _installed(root, "p1073sens-1"), out


def _failed_first_run(emerge_binary, tmp_path, qt2_rdepend):
    """Install `p1073qt-1` and `p1073sens-1`, then fail the `@world` update at
    the setup phase of `p1073qt-2` (whose `RDEPEND` is `qt2_rdepend`)."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    rc, out = _emerge(
        emerge_binary, env, "--oneshot",
        f"={CATEGORY}/p1073qt-1", f"={CATEGORY}/p1073sens-1",
    )
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073qt\n")
    _ebuild(repo, "p1073qt", "2", qt2_rdepend)
    gate = tmp_path / "gate"
    _gate_qt2(repo, gate)
    rc, out = _emerge(emerge_binary, env, "--verbose", "--update", "--deep", "@world")
    assert rc != 0, out
    assert _installed(root, "p1073sens-1"), out
    gate.write_text("")
    return root, env, repo


def test_resume_keeps_a_package_whose_blocker_left_the_tree(emerge_binary, tmp_path):
    root, env, repo = _failed_first_run(
        emerge_binary, tmp_path, f"!<{CATEGORY}/p1073sens-2"
    )
    # The tree changed: `p1073qt-2` no longer blocks anything.
    _ebuild(repo, "p1073qt", "2", "")

    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend")
    assert rc == 0, plan
    assert not any("uninstall" in r for r in _rows(plan)), plan
    assert (
        f"The original plan removed {CATEGORY}/p1073sens-1, now not because "
        f"{CATEGORY}/p1073qt-2 no longer blocks it."
    ) in plan, plan

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert _installed(root, "p1073qt-2"), out
    assert _installed(root, "p1073sens-1"), out


def test_resume_removes_a_package_a_new_blocker_names(emerge_binary, tmp_path):
    root, env, repo = _failed_first_run(emerge_binary, tmp_path, "")
    # The tree changed: `p1073qt-2` now blocks `<p1073sens-2`.
    _ebuild(repo, "p1073qt", "2", f"!<{CATEGORY}/p1073sens-2")

    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend")
    assert rc == 0, plan
    assert any("uninstall" in r and "p1073sens-1" in r for r in _rows(plan)), plan
    assert (
        f"Now also removing {CATEGORY}/p1073sens-1 (blocked by "
        f"{CATEGORY}/p1073qt-2), which was not in the original plan."
    ) in plan, plan

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert _installed(root, "p1073qt-2"), out
    assert not _installed(root, "p1073sens-1"), out
