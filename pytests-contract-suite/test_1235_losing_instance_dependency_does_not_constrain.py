"""A package needed only by the losing candidate does not constrain the plan.

`a` needs `x`, `z` and `b`; `b` needs `<x-2`; `x-2` needs `y`, which needs
`<z-2`. `x-1` wins, so `y` is needed only by the losing `x-2` and neither
constrains `z` nor appears in the plan: `z-2` is chosen, and no orphan is added
at `--backtrack=0`. Expected values from the health property that a plan adds
no package nothing needs and keeps packages as new as the others allow, and
from Portage 3.0.84 (fixture `g8_solve_indirect`, both runs, 2026-12-24).
"""

import hashlib
import os
import re
import subprocess

import pytest

_ROW = re.compile(r"^\[(?:ebuild|binary)[^\]]*\]\s+(\S+)", re.M)


def _plan(stdout):
    return {cpv.split("::")[0] for cpv in _ROW.findall(stdout)}


def _ebuild(repo, name, **deps):
    package, version = name.rsplit("-", 1)
    lines = [
        "EAPI=8",
        f'DESCRIPTION="{package}"',
        'SLOT="0"',
        'KEYWORDS="amd64"',
    ]
    for key, value in deps.items():
        lines.append(f'{key}="{value}"')
    text = "\n".join(lines) + "\n"
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    fields = [
        "DEFINED_PHASES=-",
        f"DESCRIPTION={package}",
        "EAPI=8",
        "KEYWORDS=amd64",
        "SLOT=0",
    ]
    for key, value in deps.items():
        fields.append(f"{key}={value}")
    fields.append("_md5_=" + hashlib.md5(text.encode()).hexdigest())
    (cache / name).write_text("\n".join(fields) + "\n")


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1235\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1235\n\n[t1235]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    root.mkdir(parents=True)
    _ebuild(repo, "a-1", RDEPEND="dev-libs/x dev-libs/z dev-libs/b")
    _ebuild(repo, "b-1", RDEPEND="<dev-libs/x-2")
    _ebuild(repo, "x-1")
    _ebuild(repo, "x-2", RDEPEND="dev-libs/y")
    _ebuild(repo, "y-1", RDEPEND="<dev-libs/z-2")
    _ebuild(repo, "z-1")
    _ebuild(repo, "z-2")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


@pytest.fixture
def env_kept_child(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1235k\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1235k\n\n[t1235k]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    root.mkdir(parents=True)
    _ebuild(repo, "a-1", RDEPEND="dev-libs/x dev-libs/z")
    _ebuild(repo, "x-1")
    _ebuild(repo, "x-2", RDEPEND="dev-libs/y")
    _ebuild(repo, "y-1", RDEPEND="<dev-libs/z-2")
    _ebuild(repo, "z-1")
    _ebuild(repo, "z-2")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize("backtrack", [None, 0], ids=["default-bt", "bt0"])
def test_the_losing_candidate_child_is_not_planned(emerge_binary, env, solver, backtrack):
    args = [emerge_binary, "-p", *solver]
    if backtrack is not None:
        args.append(f"--backtrack={backtrack}")
    args.append("dev-libs/a")
    result = subprocess.run(
        args, env=env, capture_output=True, text=True, timeout=120
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    plan = _plan(result.stdout)
    assert plan == {
        "dev-libs/x-1",
        "dev-libs/z-2",
        "dev-libs/b-1",
        "dev-libs/a-1",
    }, out
    assert "dev-libs/z-1" not in plan, out
    assert "dev-libs/y-1" not in plan, out
    if not solver:
        assert "<dev-libs/x-2" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_kept_candidate_child_still_constrains(emerge_binary, env_kept_child, solver):
    result = subprocess.run(
        [emerge_binary, "-p", *solver, "dev-libs/a"],
        env=env_kept_child,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    plan = _plan(result.stdout)
    assert {
        "dev-libs/x-2",
        "dev-libs/y-1",
        "dev-libs/z-1",
        "dev-libs/a-1",
    } <= plan, out
