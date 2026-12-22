"""Backlog #1102: `emerge --resume` checks the saved merge rows against the
tree and the configuration of the time of the resume.

The first run merges nothing (`p1102a-1` fails in its setup phase while a gate
file is missing) and saves `p1102a-1`, `p1102b-1`. The tree or the
configuration then changes and `--resume` runs.

Oracle: Portage 3.0.84 `depgraph._resume_depgraph`, run in
`ResolverPlayground`: a masked row, and a row with a new unsatisfied `DEPEND`
or `RDEPEND`, are dropped together with the rows that need them, under "One or
more packages have been dropped due to masking or unsatisfied dependencies";
the rest is merged. Portage skips a row whose ebuild is gone without a word;
portuale lists it (charter property 5). The end state holds the dependencies
of what was merged (charter property 1).
"""

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _rows,
    _scenario,
)
from test_1074_resume_keeps_uninstall_rows import _failed_first_run, _gate_qt2

DROPPED = "masking or unsatisfied dependencies:"


def _gate(repo, name, gate):
    """Make `<name>-1`'s `pkg_setup` die while `gate` is absent."""
    import hashlib

    ebuild = repo / CATEGORY / name / f"{name}-1.ebuild"
    ebuild.write_text(
        ebuild.read_text() + f'pkg_setup() {{ [[ -e "{gate}" ]] || die "gate"; }}\n'
    )
    cache = repo / "metadata/md5-cache" / CATEGORY / f"{name}-1"
    lines = [
        line for line in cache.read_text().splitlines()
        if not line.startswith(("_md5_=", "DEFINED_PHASES="))
    ]
    lines.append("DEFINED_PHASES=install setup")
    lines.append(f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}")
    cache.write_text("\n".join(sorted(lines)) + "\n")


def _failed_run(emerge_binary, tmp_path, *extra):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name in ("p1102a", "p1102b", "p1102c"):
        _ebuild(repo, name, "1")
    write_repo_categories(repo)
    gate = tmp_path / "gate"
    _gate(repo, "p1102a", gate)
    rc, out = _emerge(
        emerge_binary, env, "--oneshot", *extra,
        f"={CATEGORY}/p1102a-1", f"={CATEGORY}/p1102b-1",
    )
    assert rc != 0, out
    gate.write_text("")
    return root, env, repo


def _mask(tmp_path, pf):
    (tmp_path / "cfg/etc/portage/package.mask").write_text(f"={CATEGORY}/{pf}\n")


def _resume(emerge_binary, env):
    """The `--resume --pretend` plan, then the output of the real resume."""
    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend")
    assert rc == 0, plan
    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    return plan, out


def _installed_of(root):
    return [p for p in ("p1102a-1", "p1102b-1", "p1102c-1") if _installed(root, p)]


@pytest.mark.parametrize("change", ["masked", "missing"])
def test_resume_drops_an_unavailable_row(emerge_binary, tmp_path, change):
    root, env, repo = _failed_run(emerge_binary, tmp_path)
    if change == "masked":
        _mask(tmp_path, "p1102a-1")
    else:
        (repo / CATEGORY / "p1102a/p1102a-1.ebuild").unlink()
        (repo / "metadata/md5-cache" / CATEGORY / "p1102a-1").unlink()

    plan, out = _resume(emerge_binary, env)
    for text in (plan, out):
        assert DROPPED in text, text
        assert f"{CATEGORY}/p1102a-1 is masked or unavailable" in text, text
    assert not any("p1102a" in r for r in _rows(plan)), plan
    assert _installed_of(root) == ["p1102b-1"], out


@pytest.mark.parametrize("key", ["RDEPEND", "DEPEND"])
def test_resume_drops_a_row_with_a_new_unmet_dependency(
    emerge_binary, tmp_path, key
):
    root, env, repo = _failed_run(emerge_binary, tmp_path)
    if key == "RDEPEND":
        _ebuild(repo, "p1102a", "1", f"{CATEGORY}/p1102c")
    else:
        import hashlib

        ebuild = repo / CATEGORY / "p1102a/p1102a-1.ebuild"
        ebuild.write_text(ebuild.read_text() + f'DEPEND="{CATEGORY}/p1102c"\n')
        cache = repo / "metadata/md5-cache" / CATEGORY / "p1102a-1"
        lines = [
            line for line in cache.read_text().splitlines()
            if not line.startswith("_md5_=")
        ]
        lines.append(f"DEPEND={CATEGORY}/p1102c")
        lines.append(f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}")
        cache.write_text("\n".join(sorted(lines)) + "\n")

    plan, out = _resume(emerge_binary, env)
    assert f"{CATEGORY}/p1102a-1 requires {CATEGORY}/p1102c" in plan, plan
    assert _installed_of(root) == ["p1102b-1"], out


def test_resume_drops_the_rows_that_need_a_dropped_row(emerge_binary, tmp_path):
    root, env, repo = _failed_run(emerge_binary, tmp_path)
    _ebuild(repo, "p1102b", "1", f"{CATEGORY}/p1102a")
    _mask(tmp_path, "p1102a-1")

    plan, out = _resume(emerge_binary, env)
    assert f"{CATEGORY}/p1102a-1 is masked or unavailable" in plan, plan
    assert f"{CATEGORY}/p1102b-1 requires {CATEGORY}/p1102a" in plan, plan
    assert _installed_of(root) == [], out


def test_resume_of_a_nodeps_run_ignores_dependencies(emerge_binary, tmp_path):
    root, env, repo = _failed_run(emerge_binary, tmp_path, "--nodeps")
    _ebuild(repo, "p1102a", "1", f"{CATEGORY}/p1102c")

    plan, out = _resume(emerge_binary, env)
    assert DROPPED not in plan + out, plan + out
    assert _installed_of(root) == ["p1102a-1", "p1102b-1"], out


def test_resume_refuses_to_remove_a_package_a_row_now_needs(
    emerge_binary, tmp_path
):
    """`p1073qt-2` blocks `<p1073sens-2`. After the failure its ebuild also
    depends on `p1073sens`, which only the blocked `p1073sens-1` provides."""
    root, env, repo = _failed_first_run(
        emerge_binary, tmp_path, f"!<{CATEGORY}/p1073sens-2"
    )
    _ebuild(repo, "p1073qt", "2", f"!<{CATEGORY}/p1073sens-2 {CATEGORY}/p1073sens")
    _gate_qt2(repo, tmp_path / "gate")

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc != 0, out
    assert (
        f"{CATEGORY}/p1073qt-2 requires {CATEGORY}/p1073sens, "
        "which the plan removes"
    ) in out, out
    assert _installed(root, "p1073sens-1"), out
    assert _installed(root, "p1073qt-1"), out


def test_resume_refuses_a_row_whose_required_use_now_fails(emerge_binary, tmp_path):
    import hashlib

    root, env, repo = _failed_run(emerge_binary, tmp_path)
    ebuild = repo / CATEGORY / "p1102a/p1102a-1.ebuild"
    ebuild.write_text(ebuild.read_text() + 'IUSE="x"\nREQUIRED_USE="x"\n')
    cache = repo / "metadata/md5-cache" / CATEGORY / "p1102a-1"
    lines = [
        line for line in cache.read_text().splitlines()
        if not line.startswith("_md5_=")
    ]
    lines += ["IUSE=x", "REQUIRED_USE=x"]
    lines.append(f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}")
    cache.write_text("\n".join(sorted(lines)) + "\n")

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc != 0, out
    assert f"{CATEGORY}/p1102a-1 no longer satisfies REQUIRED_USE: x" in out, out
    assert _installed_of(root) == [], out
