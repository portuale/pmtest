"""Backlog #1110: a run-time and build-time dependency is planned for both roots.

`app` names `lib` in `RDEPEND` and in `DEPEND` (or `BDEPEND`). With `ROOT`
other than the running root, `lib` is needed in each of them.

Oracle: Portage 3.0.84 on the same trees (`depgraph._add_pkg_deps` queues the
build-time keys for the running root and the run-time keys for the package's
own root, as separate dependencies).
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _ebuild, _emerge, _scenario

PREFIX = "p1110"


def _package(repo, name, deps):
    """An ebuild of `_ebuild` whose dependency variables are `deps`."""
    _ebuild(repo, name, "1")
    ebuild = repo / CATEGORY / name / f"{name}-1.ebuild"
    text = ebuild.read_text().replace(
        'RDEPEND=""\n', "".join(f'{key}="{value}"\n' for key, value in deps.items())
    )
    ebuild.write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY / f"{name}-1"
    lines = [
        line
        for line in cache.read_text().splitlines()
        if not line.startswith(("_md5_", "RDEPEND"))
    ]
    lines += [f"{key}={value}" for key, value in deps.items()]
    lines.append(f"_md5_={hashlib.md5(text.encode()).hexdigest()}")
    cache.write_text("\n".join(lines) + "\n")


def _install(root, name, deps, counter):
    vdb = root / "var/db/pkg" / CATEGORY / f"{name}-1"
    vdb.mkdir(parents=True)
    record = dict(
        SLOT="0", EAPI="8", repository="t1073", CATEGORY=CATEGORY,
        PF=f"{name}-1", KEYWORDS="amd64", CONTENTS="", COUNTER=str(counter),
    )
    record.update(deps)
    for key, value in record.items():
        (vdb / key).write_text(f"{value}\n" if value else "")


@pytest.mark.parametrize(
    "build_key,installed,expected",
    [
        ("DEPEND", [], {("lib", "running"), ("lib", "target"), ("app", "target")}),
        ("BDEPEND", [], {("lib", "running"), ("lib", "target"), ("app", "target")}),
        ("DEPEND", ["lib"], {("lib", "running"), ("app", "target")}),
        ("DEPEND", ["app", "lib"], {("lib", "running")}),
    ],
    ids=["new-depend", "new-bdepend", "lib-in-target", "installed-app"],
)
def test_a_run_and_build_dependency_reaches_both_roots(
    emerge_binary, tmp_path, build_key, installed, expected
):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    lib = f"{CATEGORY}/{PREFIX}lib"
    deps = {"app": {"RDEPEND": lib, build_key: lib}, "lib": {}}
    for name, dep in deps.items():
        _package(repo, PREFIX + name, dep)
    write_repo_categories(repo)
    for counter, name in enumerate(installed, 1):
        _install(root, PREFIX + name, deps[name], counter)
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/{PREFIX}app\n")
    running = tmp_path / "running"
    (running / "var/db/pkg").mkdir(parents=True)
    env["PORTAGE_RUNNING_ROOT"] = str(running)

    rc, out = _emerge(
        emerge_binary, env, "-p", "-uD", "--with-bdeps=y", "@world"
    )

    assert rc == 0, out
    rows = [
        (
            line.split("] ")[1].split()[0].split("/")[1].removeprefix(PREFIX)[:3],
            "running" if f"to {running}" in line else "target",
        )
        for line in out.splitlines()
        if line.startswith("[ebuild")
    ]
    assert sorted(rows) == sorted(expected), out


NOTICE = "planned for the running root will be merged into ROOT"


@pytest.mark.parametrize("opt_in", [False, True], ids=["default", "opted-in"])
def test_a_merge_says_when_running_root_rows_land_in_root(
    emerge_binary, tmp_path, opt_in
):
    """Without `PORTUALE_ALLOW_RUNNING_ROOT_WRITES=1` the running root is never
    written (backlog #352), and `emerge` says so before it merges."""
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    tool = f"{CATEGORY}/{PREFIX}tool"
    _package(repo, f"{PREFIX}app", {"DEPEND": tool})
    _package(repo, f"{PREFIX}tool", {})
    write_repo_categories(repo)
    running = tmp_path / "running"
    (running / "var/db/pkg").mkdir(parents=True)
    env["PORTAGE_RUNNING_ROOT"] = str(running)
    if opt_in:
        env["PORTUALE_ALLOW_RUNNING_ROOT_WRITES"] = "1"
    else:
        env.pop("PORTUALE_ALLOW_RUNNING_ROOT_WRITES", None)

    rc, out = _emerge(emerge_binary, env, f"{CATEGORY}/{PREFIX}app")

    assert rc == 0, out
    assert (NOTICE in out) is not opt_in, out
    in_running = (running / "var/db/pkg" / CATEGORY / f"{PREFIX}tool-1").is_dir()
    in_target = (root / "var/db/pkg" / CATEGORY / f"{PREFIX}tool-1").is_dir()
    assert (in_running, in_target) == (opt_in, not opt_in), out
