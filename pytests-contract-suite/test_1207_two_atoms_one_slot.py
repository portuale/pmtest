"""Backlog #1207: two atoms of one package ask for one slot, not two.

Expected behaviour, from a health property: an update adds no package that
nothing needs. `app` depends on `>=lib-1` and on `<lib-2`; only `lib-1`
(slot 0) satisfies both, and it is installed. `lib-2` is in another slot.
Portage 3.0.84 lists nothing for the same shape (`gimp` and `gexiv2` on the
host, 2026-12-24).
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, slot="0", rdepend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, rdepend=""):
    vdb = root / "var/db/pkg/app-misc" / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", "app-misc"),
        ("PF", name),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("RDEPEND", rdepend),
        ("repository", "t1207"),
    ):
        (vdb / key).write_text(value + "\n")


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1207\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1207\n\n[t1207]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    rdepend = ">=app-misc/lib-1 <app-misc/lib-2"
    _ebuild(repo, "app-1", rdepend=rdepend)
    _ebuild(repo, "lib-1")
    _ebuild(repo, "lib-2", slot="2")
    _installed(root, "app-1", rdepend)
    _installed(root, "lib-1")
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text("app-misc/app\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_the_update_adds_no_unneeded_slot(emerge_binary, env, solver):
    result = subprocess.run(
        [emerge_binary, "-puD", *solver, "@world"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[ebuild" not in result.stdout, result.stdout
