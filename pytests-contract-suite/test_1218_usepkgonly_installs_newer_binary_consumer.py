"""Backlog #1218: `--usepkgonly` fails where a newer binary build of a stale
`:=` consumer exists and its ebuild does not.

Expected behaviour, from Portage 3.0.84 `_slot_operator_unsatisfied_probe` /
`_slot_operator_unsatisfied_backtrack` (`lib/_emerge/depgraph.py`, with
`_iter_similar_available` offering binary replacement parents) and the atlas
fixture `g3_slotop` run with `/usr/bin/emerge`: the installed `app-misc/p-1`
(bound to `dev-libs/c:0/1=`, while `dev-libs/c-2` at 0/2 is installed) is
replaced by its newer binary build built against `dev-libs/c:0/2=`. The
background binary update of the provider still works.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

LIB = "dev-libs"
APP = "app-misc"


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
        "repository": "t1218",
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
    for category, name, version, slot, depend, rdepend, build_id, build_time in entries:
        blocks.append(
            f"CPV: {category}/{name}-{version}\nDEFINED_PHASES: -\n"
            f"DESCRIPTION: {name}-{version}\nEAPI: 8\nIUSE:\nKEYWORDS: amd64\n"
            f"DEPEND: {depend}\nRDEPEND: {rdepend}\nREPO: t1218\n"
            f"SLOT: {slot}\nUSE:\nBUILD_ID: {build_id}\nBUILD_TIME: {build_time}\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(
    tmp_path,
    *,
    installed_c="2",
    binary_p=True,
    binary_p_depend="dev-libs/c:0/2=",
    binary_p_time="0",
    binary_c=True,
):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1218\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1218\n\n[t1218]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()
    _ebuild(repo, LIB, "c", "1", slot="0/1")
    _ebuild(repo, LIB, "c", "2", slot="0/2")
    write_repo_categories(repo)
    binaries = []
    if binary_p:
        binaries.append(
            (APP, "p", "1", "0", binary_p_depend, binary_p_depend, "2", binary_p_time)
        )
    if binary_c:
        binaries.append((LIB, "c", "2", "0/2", "dev-libs/c:0/2=", "dev-libs/c:0/2=", "1", "0"))
    if binaries:
        _packages_index(pkgdir, binaries)
    _installed(
        root, APP, "p", "1", slot="0",
        depend="dev-libs/c:0/1=", rdepend="dev-libs/c:0/1=",
    )
    _installed(
        root, LIB, "c", installed_c,
        slot="0/1" if installed_c == "1" else "0/2",
    )
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text(f"{APP}/p\n")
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
def test_usepkgonly_takes_the_newer_binary_build(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path)
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkgonly", "@world",
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[binary") and "app-misc/p-1-2" in rows[0], out
    assert "dev-libs/c-1" not in out, out
    assert "not rebuilt" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_newer_binary_provider_and_parent_are_taken(emerge_binary, tmp_path, solver):
    env = _scenario(tmp_path, installed_c="1", binary_p_time="2")
    rc, out, rows = _rows(
        emerge_binary, env, *solver, "--update", "--deep", "--usepkgonly", "@world",
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    joined = "\n".join(rows)
    assert "dev-libs/c-2" in joined and "[binary" in joined, out
    assert "app-misc/p-1-2" in joined, out
    assert "dev-libs/c-1" not in out, out
