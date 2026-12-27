"""`--quickpkg-direct` refuses a plan that changes the root it reads from.

The packages come straight from the running root, so that root has to stay
as it is for the whole run.
"""

from playground_support import Playground

EBUILDS = {
    "dev-libs/app-1": {"BDEPEND": "dev-libs/tool"},
    "dev-libs/tool-1": {},
}
OPTIONS = ("--usepkg", "--quickpkg-direct=y", "dev-libs/app")


def test_a_plan_that_merges_on_the_source_root_is_refused(tmp_path, emerge_binary):
    world = Playground(tmp_path, emerge_binary, ebuilds=EBUILDS, host={})
    run = world.run(*OPTIONS)
    assert run.returncode == 1
    assert f"--quickpkg-direct takes packages from '{world.host}'" in run.stderr
    assert world.run(*OPTIONS, "--json").returncode == 1


def test_a_source_root_that_stays_as_it_is_is_fine(tmp_path, emerge_binary):
    host = {"dev-libs/tool-1": {}, "dev-libs/app-1": {}}
    world = Playground(tmp_path, emerge_binary, ebuilds=EBUILDS, host=host)
    assert world.plan(*OPTIONS) == ["[binary] dev-libs/app-1"]


def test_without_the_option_the_plan_is_allowed(tmp_path, emerge_binary):
    world = Playground(tmp_path, emerge_binary, ebuilds=EBUILDS, host={})
    assert world.plan("--usepkg", "dev-libs/app") == [
        "[ebuild] dev-libs/tool-1",
        "[ebuild] dev-libs/app-1",
    ]
