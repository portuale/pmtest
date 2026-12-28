"""Backlog #1448: pubgrub keeps the default solver's plan on an @world update.

The fixture has installed packages with conditional USE dependencies, a
global USE flag no metadata mentions, and both an upgrade and a rebuild.
The pubgrub fact-preparation data structures must not change the plan.
"""

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


def _world(tmp_path, emerge_binary):
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/app-1": {"IUSE": "foo", "RDEPEND": "foo? ( dev-libs/extra ) dev-libs/lib"},
            "dev-libs/app-2": {"IUSE": "foo", "RDEPEND": "foo? ( dev-libs/extra ) dev-libs/lib"},
            "dev-libs/lib-1": {"IUSE": "bar", "RDEPEND": "bar? ( dev-libs/tool )"},
            "dev-libs/lib-2": {"IUSE": "bar", "RDEPEND": "bar? ( dev-libs/tool )"},
            "dev-libs/extra-1": {},
            "dev-libs/tool-1": {},
        },
        installed={
            "dev-libs/app-1": {
                "IUSE": "foo",
                "USE": "foo",
                "RDEPEND": "foo? ( dev-libs/extra ) dev-libs/lib",
            },
            "dev-libs/lib-1": {"IUSE": "bar", "RDEPEND": "bar? ( dev-libs/tool )"},
        },
        world=["dev-libs/app"],
        config={"make.conf": 'USE="foo bar unrelatedFlag"\n'},
    )


@SOLVERS
def test_world_update_keeps_the_conditional_dependency_plan(
    tmp_path, emerge_binary, solver
):
    world = _world(tmp_path, emerge_binary)
    assert world.plan(
        "--update", "--deep", "--newuse", *solver, "@world"
    ) == [
        "[ebuild] dev-libs/extra-1",
        "[ebuild] dev-libs/tool-1",
        "[ebuild] dev-libs/lib-2",
        "[ebuild] dev-libs/app-2",
    ]
