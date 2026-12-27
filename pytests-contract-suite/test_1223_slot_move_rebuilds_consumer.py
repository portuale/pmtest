"""Backlog #1223: a stale `:=` consumer whose ebuild moved `SLOT` rebuilds into
the new slot.

Expected behaviour, from Portage 3.0.84 `_slot_operator_unsatisfied_probe` /
`_slot_operator_unsatisfied_backtrack` / `_replace_installed_atom`
(`lib/_emerge/depgraph.py`) and the atlas fixtures `g2_slotmove` and
`g2_binslot` run with `/usr/bin/emerge` 3.0.84: the installed `app-misc/p-1`
(slot 1, built against `dev-libs/l:0/1=`) is rebuilt from its same-version
ebuild in slot 2 (`dev-libs/l:=`), with or without an older version left in
slot 1. A binary-only replacement in the new slot is taken the same way, and
the unchanged-slot control still rebuilds in slot 1.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories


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
        f"DEFINED_PHASES=-\nDEPEND={depend}\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, category, name, version, slot="0", depend="", rdepend="", build_time="0"):
    pf = f"{name}-{version}"
    vdb = root / "var/db/pkg" / category / pf
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", pf),
        ("SLOT", slot),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("DEPEND", depend),
        ("RDEPEND", rdepend),
        ("USE", ""),
        ("repository", "t1223"),
        ("BUILD_TIME", build_time),
    ):
        (vdb / key).write_text(value + "\n")


def _packages_index(pkgdir, entries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(entries)]
    for category, name, version, slot, depend, rdepend, build_time in entries:
        blocks.append(
            f"CPV: {category}/{name}-{version}\nDEFINED_PHASES: -\n"
            f"DESCRIPTION: {name}-{version}\nEAPI: 8\nIUSE:\n"
            f"KEYWORDS: amd64\nDEPEND: {depend}\nRDEPEND: {rdepend}\n"
            f"REPO: t1223\nSLOT: {slot}\nUSE:\nBUILD_TIME: {build_time}\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _env(tmp_path, *, live_slot="2", older_slot1=False, binary_slot=None):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1223\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1223\n\n[t1223]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()
    _ebuild(repo, "dev-libs", "l", "2", slot="0/2")
    if binary_slot is None:
        _ebuild(
            repo,
            "app-misc",
            "p",
            "1",
            slot=live_slot,
            depend="dev-libs/l:=",
            rdepend="dev-libs/l:=",
        )
        if older_slot1:
            _ebuild(
                repo,
                "app-misc",
                "p",
                "0",
                slot="1",
                depend="dev-libs/l:=",
                rdepend="dev-libs/l:=",
            )
    else:
        _packages_index(
            pkgdir,
            [
                (
                    "app-misc",
                    "p",
                    "1",
                    binary_slot,
                    "dev-libs/l:0/2=",
                    "dev-libs/l:0/2=",
                    "2",
                ),
                ("dev-libs", "l", "2", "0/2", "", "", "1"),
            ],
        )
    write_repo_categories(repo)
    _installed(
        root,
        "app-misc",
        "p",
        "1",
        slot="1",
        depend="dev-libs/l:0/1=",
        rdepend="dev-libs/l:0/1=",
        build_time="1",
    )
    _installed(root, "dev-libs", "l", "2", slot="0/2")
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text("app-misc/p\n")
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
def test_slot_move_rebuilds_the_consumer_into_the_new_slot(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path, live_slot="2")
    rc, out, rows = _rows(emerge_binary, env, *solver, "--update", "--deep", "@world")
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild") and "app-misc/p-1:2::" in rows[0], out
    assert "[1:1::" in rows[0], out
    assert "no ebuilds to satisfy" not in out, out
    assert "slot conflict" not in out.lower(), out
    assert "stale slot-operator binding" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_slot_move_with_an_older_version_in_the_old_slot(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path, live_slot="2", older_slot1=True)
    rc, out, rows = _rows(emerge_binary, env, *solver, "--update", "--deep", "@world")
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild") and "app-misc/p-1:2::" in rows[0], out
    assert "slot conflict" not in out.lower(), out
    assert "no ebuilds to satisfy" not in out, out
    assert "stale slot-operator binding" not in out, out


def test_unchanged_slot_still_rebuilds_in_its_slot(emerge_binary, tmp_path):
    """Control step of `g2_slotmove`: with SLOT unchanged the default solver
    keeps rebuilding `app-misc/p-1` in slot 1, as Portage does. (Pubgrub's
    stale-pin bridge is a separate gap, not part of this slot-move fix.)"""
    env = _env(tmp_path, live_slot="1")
    rc, out, rows = _rows(emerge_binary, env, "--update", "--deep", "@world")
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild  rR    ]") and "app-misc/p-1:1::" in rows[0], out
    assert "slot conflict" not in out.lower(), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_binary_only_slot_move_takes_the_new_slot_binary(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path, binary_slot="2")
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg", "@world"
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[binary") and "app-misc/p-1:2::" in rows[0], out
    assert "no ebuilds to satisfy" not in out, out
    assert "slot conflict" not in out.lower(), out
    assert "stale slot-operator binding" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_binary_unchanged_slot_control_stays_binary(emerge_binary, tmp_path, solver):
    env = _env(tmp_path, binary_slot="1")
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkg", "@world"
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[binary") and "app-misc/p-1:1::" in rows[0], out
    assert "slot conflict" not in out.lower(), out
