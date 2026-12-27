"""Backlog #1277: an installed `||` provider gone from the tree is kept.

Expected from Portage 3.0.84 on atlas fixtures `g13_orvis gone` and
`g13_orvis_new gone` (2026-12-24): `dev-libs/a-1` installed, no longer in the
tree, satisfies `|| ( dev-libs/a dev-libs/b )`; `dev-libs/b` is not merged.
Under `--update` a masked installed provider (`KEYWORDS=~amd64` against
`ACCEPT_KEYWORDS=amd64`) is invisible, so Portage replaces it with `b`.

Temporary roots and a generated repository. The oracle is the exit status and
the merge rows.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories


def _ebuild(repo, cp, rdepend=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cp, rdepend="", keywords="amd64"):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    vdb = root / "var/db/pkg" / category / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", f"{package}-{version}"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", keywords),
        ("RDEPEND", rdepend),
        ("repository", "t1277"),
    ):
        (vdb / key).write_text(value + "\n")


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1277\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1277\n\n[t1277]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return repo, root, env


def _rows(stdout):
    return "".join(line for line in stdout.splitlines() if line.startswith("["))


def _run(emerge_binary, env, args):
    return subprocess.run(
        [str(emerge_binary), "--pretend", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )


def _world_or_consumer(tmp_path, *, unmasked_keywords="amd64"):
    repo, root, env = _scenario(tmp_path)
    or_dep = "|| ( dev-libs/a dev-libs/b )"
    _ebuild(repo, "dev-libs/b-1")
    _ebuild(repo, "dev-libs/p-1", rdepend=or_dep)
    _installed(root, "dev-libs/a-1", keywords=unmasked_keywords)
    _installed(root, "dev-libs/p-1", rdepend=or_dep)
    (root / "var/lib/portage/world").write_text("dev-libs/p\n")
    write_repo_categories(repo)
    return repo, root, env


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_world_update_keeps_the_installed_gone_provider(emerge_binary, tmp_path, solver):
    _repo, _root, env = _world_or_consumer(tmp_path)
    run = _run(emerge_binary, env, [*solver, "--update", "--deep", "@world"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/b-1" not in rows, out
    assert "dev-libs/a-1" not in rows, out
    assert "dev-libs/p-1" not in rows, out
    assert "skipped" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_consumer_reinstall_keeps_the_installed_gone_provider(emerge_binary, tmp_path, solver):
    _repo, _root, env = _world_or_consumer(tmp_path)
    run = _run(emerge_binary, env, [*solver, "dev-libs/p"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/p-1" in rows, out
    assert "dev-libs/b-1" not in rows, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_new_consumer_uses_the_installed_gone_provider(emerge_binary, tmp_path, solver):
    repo, root, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/b-1")
    _ebuild(repo, "dev-libs/q-1", rdepend="|| ( dev-libs/a dev-libs/b )")
    _installed(root, "dev-libs/a-1")
    write_repo_categories(repo)
    run = _run(emerge_binary, env, [*solver, "dev-libs/q"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/q-1" in rows, out
    assert "dev-libs/b-1" not in rows, out
    assert "dev-libs/a-1" not in rows, out


def test_update_replaces_a_masked_installed_gone_provider(emerge_binary, tmp_path):
    """Portage 3.0.84 `g13_orvis_new gone` run 1: the installed copy is keyword
    masked, so `--update` pulls `dev-libs/b-1` instead."""
    repo, root, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/b-1")
    _ebuild(repo, "dev-libs/q-1", rdepend="|| ( dev-libs/a dev-libs/b )")
    _installed(root, "dev-libs/a-1", keywords="~amd64")
    write_repo_categories(repo)
    run = _run(emerge_binary, env, ["--update", "--deep", "dev-libs/q"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/b-1" in rows, out
    assert "dev-libs/q-1" in rows, out


def test_without_the_installed_provider_the_alternative_is_merged(emerge_binary, tmp_path):
    repo, _root, env = _scenario(tmp_path)
    _ebuild(repo, "dev-libs/b-1")
    _ebuild(repo, "dev-libs/q-1", rdepend="|| ( dev-libs/a dev-libs/b )")
    write_repo_categories(repo)
    run = _run(emerge_binary, env, ["dev-libs/q"])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = _rows(run.stdout)
    assert "dev-libs/b-1" in rows, out
    assert "dev-libs/q-1" in rows, out
