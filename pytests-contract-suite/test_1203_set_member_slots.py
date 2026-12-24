"""Backlog #1203: a set member does not update a lower installed slot.

Expected behaviour, from Portage's `depgraph.py` (`select_files`): the extra
slots of `_greedy_slots` are added only for atoms written on the command line
(`isinstance(arg, AtomArg)`), not for members of `@world`. With slot 1
installed and a newer slot 2 available, `-u @world` shows slot 2 alone, while
`-u app-misc/multi` also upgrades slot 1.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, version, slot):
    text = f'EAPI=8\nDESCRIPTION="multi"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
    pkg = repo / "app-misc/multi"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"multi-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"multi-{version}").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=multi\nEAPI=8\nKEYWORDS=amd64\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1203\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1203\n\n[t1203]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    for version, slot in (("1.0", "1"), ("1.1", "1"), ("2", "2")):
        _ebuild(repo, version, slot)
    vdb = root / "var/db/pkg/app-misc/multi-1.0"
    vdb.mkdir(parents=True)
    for name, value in (
        ("CATEGORY", "app-misc"),
        ("PF", "multi-1.0"),
        ("SLOT", "1"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("repository", "t1203"),
    ):
        (vdb / name).write_text(value + "\n")
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text("app-misc/multi\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


def _rows(emerge_binary, env, *args):
    result = subprocess.run(
        [emerge_binary, *args], env=env, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return sorted(
        line.split("] ", 1)[1].split()[0].split("::")[0]
        for line in result.stdout.splitlines()
        if line.startswith("[ebuild")
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_only_a_named_atom_upgrades_the_lower_slot(emerge_binary, env, solver):
    assert _rows(emerge_binary, env, "-pu", *solver, "@world") == ["app-misc/multi-2"]
    assert _rows(emerge_binary, env, "-pu", *solver, "app-misc/multi") == [
        "app-misc/multi-1.1",
        "app-misc/multi-2",
    ]
