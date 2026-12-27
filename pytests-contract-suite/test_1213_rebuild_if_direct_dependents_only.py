"""Backlog #1213: `--rebuild-if-*` rebuilds the direct dependents only.

Expected behaviour, from Portage 3.0.84 `_rebuild_config` (`g1_rb_cascade`
and `g4_rebuild` atlas cases, 2026-12-24): after `a` is upgraded, its
installed build-time dependent `b` is rebuilt; `c` and `d`, which depend on
`b`, are not, because `b` is already in Portage's `rebuild_list`
(`orig_rebuild_list` in `_needs_rebuild`). Without the flag the chain is not
rebuilt at all.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, depend=""):
    package, version = name.rsplit("-", 1)
    rdepend = f'RDEPEND="{depend}"\n' if depend else 'RDEPEND=""\n'
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\n{rdepend}'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDEPEND={depend}\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={depend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, depend=""):
    vdb = root / "var/db/pkg/dev-libs" / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", "dev-libs"),
        ("PF", name),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("DEPEND", depend),
        ("RDEPEND", depend),
        ("USE", ""),
        ("repository", "t1213"),
    ):
        (vdb / key).write_text(value + "\n")


def _env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1213\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1213\n\n[t1213]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "a-1")
    _ebuild(repo, "a-2")
    _ebuild(repo, "b-1", "dev-libs/a")
    _ebuild(repo, "c-1", "dev-libs/b")
    _ebuild(repo, "d-1", "dev-libs/c")
    _installed(root, "a-1")
    _installed(root, "b-1", "dev-libs/a")
    _installed(root, "c-1", "dev-libs/b")
    _installed(root, "d-1", "dev-libs/c")
    runtime = root / "var/lib/portage"
    runtime.mkdir(parents=True)
    (runtime / "world").write_text("dev-libs/d\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


def _rows(env, emerge_binary, *args):
    result = subprocess.run(
        [emerge_binary, "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout, [
        line for line in result.stdout.splitlines() if line.startswith("[ebuild")
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_only_the_direct_dependent_rebuilds(emerge_binary, tmp_path, solver):
    env = _env(tmp_path)
    out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--rebuild-if-unbuilt",
        "@world",
    )
    assert len(rows) == 2, out
    assert rows[0].startswith("[ebuild     U  ] dev-libs/a-2"), out
    assert rows[1].startswith("[ebuild  rR    ] dev-libs/b-1"), out
    assert "dev-libs/c-1" not in out, out
    assert "dev-libs/d-1" not in out, out
    assert "Total: 2 packages (1 upgrade, 1 reinstall)" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_without_the_flag_the_chain_stays_installed(emerge_binary, tmp_path, solver):
    env = _env(tmp_path)
    out, rows = _rows(env, emerge_binary, *solver, "--update", "--deep", "@world")
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild     U  ] dev-libs/a-2"), out
    for pkg in ("dev-libs/b-1", "dev-libs/c-1", "dev-libs/d-1"):
        assert pkg not in out, out


@pytest.mark.parametrize("flag", [["--rebuild-if-new-ver=y"], []], ids=["rebuild", "plain"])
def test_pubgrub_says_when_it_is_not_used(emerge_binary, tmp_path, flag):
    run = subprocess.run(
        [emerge_binary, "--pretend", "--solver=pubgrub", *flag, "--update", "@world"],
        env=_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert ("--solver=pubgrub is not used" in run.stderr) == bool(flag), run.stderr
