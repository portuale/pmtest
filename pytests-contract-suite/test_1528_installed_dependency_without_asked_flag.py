"""Backlog #1528: an installed package built without the asked USE flag does
not meet a dependency, so its rebuild is merged before the consumer.

`app-2` build-depends on `tool[python_targets_python3_14]`. `tool` is rebuilt,
and build-depends on `app`, which the installed `app-1` meets. That makes a
build-time loop, and the only edge that may be dropped to break it is the one
an installed package really meets:

* installed `tool` built for 3.13 only: `app-2`'s edge is unmet, `tool`'s edge
  is met by `app-1`, so the order is `tool`, `app`;
* if the installed check ignored the USE dependency, both edges would count as
  met and the scheduler would drop the wrong one: `app`, `tool`.

The second test is the control. With an installed `tool` that does have the
flag (rebuilt for another one), `app` is merged first. If it ever stops doing
so, the order no longer depends on the installed check and the first test
guards nothing.
"""

from playground_support import Playground, both_solvers

OLD = "python_targets_python3_13"
NEW = "python_targets_python3_14"


def _plan(tmp_path, emerge_binary, solver, installed_iuse, installed_use):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-python/app-1": {},
            "dev-python/app-2": {"DEPEND": f"dev-python/tool[{NEW}(-)]"},
            "dev-python/tool-1": {"IUSE": f"{OLD} {NEW}", "DEPEND": "dev-python/app"},
        },
        installed={
            "dev-python/app-1": {},
            "dev-python/tool-1": {
                "IUSE": installed_iuse,
                "USE": installed_use,
                "DEPEND": "dev-python/app",
            },
        },
        world=["dev-python/app"],
        config={"make.conf": f'USE="{OLD} {NEW}"\n'},
    )
    return world.plan("--update", "--deep", "--newuse", *solver, "dev-python/app")


@both_solvers
def test_rebuilt_dependency_is_merged_before_its_consumer(
    tmp_path, emerge_binary, solver
):
    assert _plan(tmp_path, emerge_binary, solver, OLD, OLD) == [
        "[ebuild] dev-python/tool-1",
        "[ebuild] dev-python/app-2",
    ]


@both_solvers
def test_installed_dependency_with_the_flag_lets_the_consumer_go_first(
    tmp_path, emerge_binary, solver
):
    assert _plan(tmp_path, emerge_binary, solver, f"{OLD} {NEW}", NEW) == [
        "[ebuild] dev-python/app-2",
        "[ebuild] dev-python/tool-1",
    ]
