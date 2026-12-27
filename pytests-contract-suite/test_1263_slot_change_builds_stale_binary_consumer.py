"""Backlog #1263: `--usepkg` keeps a new sub-slot paired with a consumer
binary built for the old one.

Expected behaviour, from Portage 3.0.84 `_slot_conflict_backtrack_abi` /
`_slot_operator_update_probe` / `_slot_operator_update_backtrack`
(`lib/_emerge/depgraph.py`, `slot_operator_mask_built`) and the atlas fixture
`g11_slotbt newparent` run with `/usr/bin/emerge`: the stale binary
`dev-libs/a-1` (built against `dev-libs/b:0/1=`) is masked, so `dev-libs/b-2`
(0/2) merges and `dev-libs/a-1` is built from its ebuild (`dev-libs/b:=`).
A matching newer binary (`dev-libs/b:0/2=`) stays takeable.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, category, name, version, slot="0", depend="", rdepend=""):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nRDEPEND="{rdepend}"\n'
    )
    pkg = repo / category / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"DEPEND={depend}\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, category, name, version, slot="0", depend="", rdepend=""):
    pf = f"{name}-{version}"
    entry = root / "var/db/pkg" / category / pf
    entry.mkdir(parents=True)
    fields = {
        "CATEGORY": category,
        "PF": pf,
        "SLOT": slot,
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "DEPEND": depend,
        "RDEPEND": rdepend,
        "repository": "t1263",
        "BUILD_TIME": "0",
        "COUNTER": "1",
        "DESCRIPTION": pf,
        "USE": "",
        "IUSE": "",
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _packages_index(pkgdir, entries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(entries)]
    for category, name, version, slot, depend, rdepend, build_id in entries:
        blocks.append(
            f"CPV: {category}/{name}-{version}\nDEFINED_PHASES: -\n"
            f"DESCRIPTION: {name}-{version}\nEAPI: 8\nIUSE:\nKEYWORDS: amd64\n"
            f"DEPEND: {depend}\nRDEPEND: {rdepend}\nREPO: t1263\n"
            f"SLOT: {slot}\nUSE:\nBUILD_ID: {build_id}\nBUILD_TIME: 0\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(tmp_path, *, binary_depend="dev-libs/b:0/1=", installed_b=True):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1263\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1263\n\n[t1263]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()
    _ebuild(repo, CATEGORY, "a", "1", depend="dev-libs/b:=", rdepend="dev-libs/b:=")
    _ebuild(repo, CATEGORY, "b", "1", slot="0/1")
    _ebuild(repo, CATEGORY, "b", "2", slot="0/2")
    write_repo_categories(repo)
    _packages_index(
        pkgdir,
        [(CATEGORY, "a", "1", "0", binary_depend, binary_depend, "1")],
    )
    if installed_b:
        _installed(root, CATEGORY, "b", "1", slot="0/1")
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text(f"{CATEGORY}/b\n" if installed_b else "")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(pkgdir)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    return run.returncode, out, [
        line for line in run.stdout.splitlines() if line.startswith("[")
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_stale_binary_gives_way_to_its_ebuild(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path)
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg",
        "dev-libs/a", "@world",
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    assert "dev-libs/b-2" in rows[0] and rows[0].startswith("[ebuild"), out
    assert "dev-libs/b-1" not in out, out
    assert rows[1].startswith("[ebuild") and "dev-libs/a-1" in rows[1], out
    assert "[binary" not in out, out
    assert "not rebuilt" not in out, out
    assert "slot conflict" not in out.lower(), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_matching_newer_binary_is_still_used(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, binary_depend="dev-libs/b:0/2=")
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg",
        "dev-libs/a", "@world",
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    assert "dev-libs/b-2" in rows[0] and rows[0].startswith("[ebuild"), out
    assert rows[1].startswith("[binary") and "dev-libs/a-1" in rows[1], out
    assert "slot conflict" not in out.lower(), out
