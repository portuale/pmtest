"""A blocker speaks about the root its dependency class speaks about.

PMS, "Dependency classes": `BDEPEND` is needed on the system that builds,
`DEPEND` in `SYSROOT` (the host here), `RDEPEND` where the package is installed.
So a tool merged on the host is checked against the host, never the target.
"""

import json

import pytest
from playground_support import Playground

OLD = {"dev-libs/old-1": {}}


def _tool(blocker, **app):
    return {
        "dev-libs/app-1": {"BDEPEND": "dev-libs/tool", **app},
        "dev-libs/tool-1": {"RDEPEND": blocker},
        **OLD,
    }


@pytest.mark.parametrize("blocker", ["!!dev-libs/old", "!dev-libs/old"])
def test_a_host_tool_blocked_by_the_host_is_refused(tmp_path, emerge_binary, blocker):
    world = Playground(tmp_path, emerge_binary, ebuilds=_tool(blocker), host=OLD)
    run = world.run("dev-libs/app")
    assert run.returncode == 1
    assert "blocking dev-libs/tool-1" in run.out
    assert "[uninstall" not in run.out


def test_a_host_tool_ignores_what_the_target_has(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=_tool("!!dev-libs/old"),
        installed=OLD,
        world=["dev-libs/old"],
        host={},
    )
    assert world.plan("dev-libs/app") == [
        "[ebuild] dev-libs/tool-1",
        "[ebuild] dev-libs/app-1",
    ]


@pytest.mark.parametrize(
    "key,on_host,on_target",
    [("BDEPEND", 1, 0), ("DEPEND", 1, 0), ("RDEPEND", 0, 1)],
)
def test_each_class_looks_at_its_own_root(
    tmp_path, emerge_binary, key, on_host, on_target
):
    ebuilds = {"dev-libs/app-1": {key: "!!dev-libs/old"}, **OLD}
    for place, expected in (("host", on_host), ("installed", on_target)):
        world = Playground(
            tmp_path / place,
            emerge_binary,
            ebuilds=ebuilds,
            world=["dev-libs/old"],
            **({"host": {}} | {place: OLD}),
        )
        run = world.run("dev-libs/app")
        assert run.returncode == expected, (place, run.out)


def test_an_upgrade_on_the_host_comes_before_the_tool_it_frees(tmp_path, emerge_binary):
    ebuilds = _tool("!!<dev-libs/lib-2", BDEPEND="dev-libs/tool >=dev-libs/lib-2")
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds | {"dev-libs/lib-2": {}},
        host={"dev-libs/lib-1": {}},
    )
    assert world.plan("dev-libs/app") == [
        "[ebuild] dev-libs/lib-2",
        "[ebuild] dev-libs/tool-1",
        "[ebuild] dev-libs/app-1",
    ]


def test_the_row_is_on_the_copy_that_has_to_wait(tmp_path, emerge_binary):
    ebuilds = _tool("!!<dev-libs/lib-2 >=dev-libs/lib-2", RDEPEND="dev-libs/tool")
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds | {"dev-libs/lib-2": {}},
        installed={"dev-libs/lib-1": {}},
        host={"dev-libs/lib-2": {}},
    )
    run = world.run("--json", "dev-libs/app")
    assert run.returncode == 0, run.out
    plan = json.loads(run.stdout.splitlines()[-1])
    tools = {
        entry["builds_against_running_root"] is None: bool(entry["blockers"])
        for entry in plan["entries"]
        if entry["package"] == "tool"
    }
    assert tools == {True: True, False: False}


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]])
def test_a_strong_block_on_its_own_old_version(tmp_path, emerge_binary, solver):
    """PMS, "Block operator": only a *weak* block on the package itself is void.

    An upgrade leaves both versions in place for a moment, which matters where
    the old one may be running.
    """
    versions = {"dev-libs/app-2": {"RDEPEND": "!!<dev-libs/app-2"}}
    installed = {"dev-libs/app-1": {}}
    for name, host, code in (("same", None, 1), ("other", {}, 0)):
        world = Playground(
            tmp_path / name,
            emerge_binary,
            ebuilds=versions,
            installed=installed,
            host=host,
        )
        run = world.run(*solver, "dev-libs/app")
        assert run.returncode == code, run.out
    weak = {"dev-libs/app-2": {"RDEPEND": "!<dev-libs/app-2"}}
    world = Playground(tmp_path / "weak", emerge_binary, ebuilds=weak, installed=installed)
    assert world.plan(*solver, "dev-libs/app") == ["[ebuild] dev-libs/app-2"]
