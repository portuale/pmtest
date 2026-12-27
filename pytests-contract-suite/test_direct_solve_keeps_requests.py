"""Solving a slot conflict in place must not lose what the user asked for.

The expected plans come from the charter, not from a Portage run: a requested
package is installed, an unneeded one is not, the same command gives the same
plan, and a dependency on `virtual/x[flag]` is met or reported.

Every scenario pits `x-2` against `x-1`: `d/a` wants any `x`, `d/b` wants an
older one, so `x-2` and what only it needs leave the plan.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


def _ebuild(repo, cpv, slot="0", rdepend="", iuse=""):
    category, pf = cpv.split("/")
    package, _ = pf.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'IUSE="{iuse}"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nIUSE={iuse}\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


class _World:
    def __init__(self, tmp_path, emerge, ebuilds):
        self.emerge = str(emerge)
        repo, cfg, root = (tmp_path / name for name in ("repo", "cfg", "root"))
        for path in (
            cfg / "etc/portage",
            repo / "profiles/default",
            repo / "metadata",
            root / "var/lib/portage",
        ):
            path.mkdir(parents=True)
        (repo / "profiles/repo_name").write_text("keep\n")
        (repo / "profiles/default/make.defaults").write_text(
            'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
        )
        (repo / "profiles/default/eapi").write_text("8\n")
        (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
        (cfg / "etc/portage/repos.conf").write_text(
            f"[DEFAULT]\nmain-repo = keep\n\n[keep]\nlocation = {repo}\n"
        )
        (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
        (root / "var/lib/portage/world").write_text("")
        for args in ebuilds:
            _ebuild(repo, **args)
        write_repo_categories(repo)
        self.env = dict(
            os.environ,
            PORTAGE_CONFIGROOT=str(cfg),
            ROOT=str(root),
            PORTAGE_RUNNING_ROOT=str(root),
            NOCOLOR="yes",
        )
        self.env.pop("EMERGE_DEFAULT_OPTS", None)

    def run(self, *args, timeout=60):
        return subprocess.run(
            [self.emerge, "--pretend", *args],
            capture_output=True,
            text=True,
            check=False,
            env=self.env,
            timeout=timeout,
        )

    def plan(self, *args):
        run = self.run(*args)
        assert run.returncode == 0, run.stdout + run.stderr
        return [
            line.split("]", 1)[1].split()[0].split(":")[0]
            for line in run.stdout.splitlines()
            if line.startswith("[")
        ]


def _conflict(x2_needs, w2_needs="", extra=()):
    return [
        {"cpv": "dev-libs/a-1", "rdepend": "dev-libs/x dev-libs/w dev-libs/b"},
        {"cpv": "dev-libs/b-1", "rdepend": "<dev-libs/x-2 <dev-libs/w-2"},
        {"cpv": "dev-libs/x-1"},
        {"cpv": "dev-libs/x-2", "rdepend": x2_needs},
        {"cpv": "dev-libs/w-1"},
        {"cpv": "dev-libs/w-2", "rdepend": w2_needs},
        *extra,
    ]


@SOLVERS
def test_a_requested_package_stays_when_the_loser_needed_it(emerge_binary, tmp_path, solver):
    world = _World(
        tmp_path, emerge_binary, _conflict("dev-libs/y", extra=[{"cpv": "dev-libs/y-1"}])
    )
    for order in (["dev-libs/a", "dev-libs/y"], ["dev-libs/y", "dev-libs/a"]):
        plan = world.plan(*solver, "--backtrack=0", *order)
        assert "dev-libs/y-1" in plan, plan
        assert "dev-libs/x-2" not in plan, plan
    assert "dev-libs/y-1" not in world.plan(*solver, "--backtrack=0", "dev-libs/a")


@SOLVERS
def test_what_two_losers_shared_leaves_the_plan_every_time(emerge_binary, tmp_path, solver):
    """`c` is needed by both losers over paths of different length."""
    extra = [
        {"cpv": "dev-libs/p1-1", "rdepend": "dev-libs/c"},
        {"cpv": "dev-libs/p2-1", "rdepend": "dev-libs/q"},
        {"cpv": "dev-libs/q-1", "rdepend": "dev-libs/c"},
        {"cpv": "dev-libs/c-1"},
    ]
    world = _World(
        tmp_path, emerge_binary, _conflict("dev-libs/p1", "dev-libs/p2", extra=extra)
    )
    plans = {tuple(world.plan(*solver, "--backtrack=0", "dev-libs/a")) for _ in range(20)}
    assert len(plans) == 1, plans
    assert sorted(plans.pop()) == ["dev-libs/a-1", "dev-libs/b-1", "dev-libs/w-1", "dev-libs/x-1"]


def test_a_use_dependency_on_a_virtual_is_not_dropped(emerge_binary, tmp_path):
    """The lower slot wins the ranking, but has the flag off as well."""
    ebuilds = [
        {"cpv": "app-misc/app-1", "rdepend": "virtual/jdk[headless]"},
        {"cpv": "virtual/jdk-1", "slot": "1", "iuse": "headless", "rdepend": "dev-java/old"},
        {"cpv": "virtual/jdk-2", "slot": "2", "iuse": "headless", "rdepend": "dev-java/none"},
        {"cpv": "dev-java/old-1"},
    ]
    world = _World(tmp_path, emerge_binary, ebuilds)
    run = world.run("--backtrack=0", "app-misc/app")
    assert run.returncode != 0, run.stdout + run.stderr


def test_many_overlapping_any_of_groups_resolve_quickly(emerge_binary, tmp_path):
    count = 20
    groups = " ".join(f"|| ( dev-libs/common dev-libs/p{i} )" for i in range(count))
    ebuilds = [
        {"cpv": "app-misc/app-1", "rdepend": groups},
        {"cpv": "dev-libs/common-1"},
        *({"cpv": f"dev-libs/p{i}-1"} for i in range(count)),
    ]
    world = _World(tmp_path, emerge_binary, ebuilds)
    assert world.run("app-misc/app", timeout=30).returncode == 0
