"""Backlog #1215: a new slot rebuilds only the dependents of that slot.

Expected behaviour, from Portage 3.0.84 `_rebuild_config` (`g4_rebuild`
atlas case, 2026-12-24): `b` build-depends on `dev-libs/c:1`. Merging a new
`dev-libs/c:2` slot is not a merge of the instance `b` depends on, so
`--rebuild-if-unbuilt` and `--rebuild-if-new-ver` leave `b` installed. A
same-slot upgrade of `dev-libs/c:1` still rebuilds `b`.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, slot, depend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nRDEPEND=""\n'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDEPEND={depend}\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND=\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, slot, depend=""):
    vdb = root / "var/db/pkg/dev-libs" / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", "dev-libs"),
        ("PF", name),
        ("SLOT", slot),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("DEPEND", depend),
        ("RDEPEND", ""),
        ("USE", ""),
        ("repository", "t1215"),
    ):
        (vdb / key).write_text(value + "\n")


def _env(tmp_path, new_slot):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1215\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1215\n\n[t1215]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "c-1", "1")
    _ebuild(repo, "c-2", "2" if new_slot else "1")
    _ebuild(repo, "b-1", "0", "dev-libs/c:1")
    _installed(root, "c-1", "1")
    _installed(root, "b-1", "0", "dev-libs/c:1")
    runtime = root / "var/lib/portage"
    runtime.mkdir(parents=True)
    (runtime / "world").write_text("dev-libs/b\ndev-libs/c:1\n")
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
    "flag", ["--rebuild-if-unbuilt", "--rebuild-if-new-ver"]
)
def test_a_new_slot_does_not_rebuild_another_slots_dependent(
    emerge_binary, tmp_path, flag, solver
):
    env = _env(tmp_path, new_slot=True)
    out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        flag,
        "dev-libs/c:2",
        "@world",
    )
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild  NS    ] dev-libs/c-2:2"), out
    assert "dev-libs/b-1" not in out, out
    assert "Total: 1 package (1 in new slot)" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_same_slot_upgrade_still_rebuilds_its_dependent(emerge_binary, tmp_path, solver):
    env = _env(tmp_path, new_slot=False)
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
    assert rows[0].startswith("[ebuild     U  ] dev-libs/c-2"), out
    assert rows[1].startswith("[ebuild  rR    ] dev-libs/b-1"), out
