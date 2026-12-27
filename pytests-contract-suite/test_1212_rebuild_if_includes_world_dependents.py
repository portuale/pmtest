"""Backlog #1212: `--rebuild-if-*` on an atom keeps the world dependents.

Expected behaviour, from Portage 3.0.84 `_rebuild_config` (`g1_rb_atom`
atlas case, 2026-12-24): `--rebuild-if-*` turns on the complete graph, so an
installed package in `@world` whose build-time dependency is merged this run
is force-reinstalled. An installed dependent that is not reached from the
required sets is still left alone.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, depend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nRDEPEND="{depend}"\n'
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
        ("repository", "t1212"),
    ):
        (vdb / key).write_text(value + "\n")


def _env(tmp_path, world):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1212\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1212\n\n[t1212]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "a-1")
    _ebuild(repo, "a-2")
    _ebuild(repo, "b-1", "dev-libs/a")
    _installed(root, "a-1")
    _installed(root, "b-1", "dev-libs/a")
    runtime = root / "var/lib/portage"
    runtime.mkdir(parents=True)
    (runtime / "world").write_text(world)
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
@pytest.mark.parametrize(
    "flag", ["--rebuild-if-unbuilt", "--rebuild-if-new-ver", "--rebuild-if-new-rev"]
)
def test_world_dependent_rebuilds_for_an_atom(emerge_binary, tmp_path, flag, solver):
    env = _env(tmp_path, "dev-libs/b\n")
    out, rows = _rows(env, emerge_binary, *solver, flag, "dev-libs/a")
    assert len(rows) == 2, out
    assert rows[0].startswith("[ebuild     U  ] dev-libs/a-2"), out
    assert rows[1].startswith("[ebuild  rR    ] dev-libs/b-1"), out
    assert "Total: 2 packages (1 upgrade, 1 reinstall)" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_unreached_dependent_stays_absent(emerge_binary, tmp_path, solver):
    env = _env(tmp_path, "")
    out, rows = _rows(env, emerge_binary, *solver, "--rebuild-if-unbuilt", "dev-libs/a")
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild     U  ] dev-libs/a-2"), out
    assert "dev-libs/b-1" not in out, out
