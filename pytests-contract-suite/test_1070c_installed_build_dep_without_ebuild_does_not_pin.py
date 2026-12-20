"""Backlog #1070 (go/scc): an installed package whose ebuild no longer exists
must not pin the slot of its build dependency.

`p1070cscc-1` is installed and in world, but its repository `guru` is not
configured, so neither an ebuild nor a binary exists for it. Its BDEPEND
recorded `>=p1070cgo-1:0/1=`. `p1070cgo` moves from 0/1 to 0/2 because the world
package `p1070ctool` needs `>=p1070cgo-2` to build.

Charter: a built package does not need its build dependencies to keep working;
no slot holds two packages; packages are as new as possible. Portage 3.0.84
treats an installed package's BDEPEND as optional under `--with-bdeps=y`, drops
the unsatisfiable one, notes that `p1070cscc` has no ebuild, upgrades go and
exits 0. The plan must not report a slot conflict and must not rebuild scc.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version, slot, rdepend="", bdepend=""):
    """One tree ebuild with its md5-cache entry."""
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\nBDEPEND="{bdepend}"\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"BDEPEND={bdepend}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, version, slot, bdepend="", repository="t1070c"):
    """One VDB entry, with the files Portage and portuale both read."""
    pf = f"{name}-{version}"
    entry = root / "var/db/pkg" / CATEGORY / pf
    entry.mkdir(parents=True)
    fields = {
        "CATEGORY": CATEGORY,
        "PF": pf,
        "SLOT": slot,
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "RDEPEND": "",
        "BDEPEND": bdepend,
        "repository": repository,
        "COUNTER": "1",
        "DESCRIPTION": pf,
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _packages_index(pkgdir, binaries):
    """A PKGDIR `Packages` index listing `binaries`, each (name, version,
    slot, bdepend). Index-only entries are what the other pmtest fixtures use."""
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(binaries)]
    for name, version, slot, bdepend in binaries:
        blocks.append(
            f"BDEPEND: {bdepend}\nCPV: {CATEGORY}/{name}-{version}\n"
            f"DEFINED_PHASES: -\nDESCRIPTION: {name}-{version}\nEAPI: 8\nIUSE:\n"
            f"KEYWORDS: amd64\nREPO: t1070c\nSLOT: {slot}\nUSE:\nBUILD_ID: 1\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(tmp_path, binaries=False):
    """Config root, target root and the child environment. With `binaries`,
    PKGDIR holds `p1070cgo-2` and a `p1070ctool-2` built against it."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1070c\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1070c\n\n[t1070c]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    _ebuild(repo, "p1070cgo", "1", "0/1")
    _ebuild(repo, "p1070cgo", "2", "0/2")
    _ebuild(repo, "p1070ctool", "2", "0", bdepend=f">={CATEGORY}/p1070cgo-2:=")
    write_repo_categories(repo)
    if binaries:
        _packages_index(
            pkgdir,
            [
                ("p1070cgo", "2", "0/2", ""),
                ("p1070ctool", "2", "0", f">={CATEGORY}/p1070cgo-2:0/2="),
            ],
        )

    go_dep = f">={CATEGORY}/p1070cgo-1:0/1="
    _installed(root, "p1070cgo", "1", "0/1")
    _installed(root, "p1070ctool", "1", "0", go_dep)
    _installed(root, "p1070cscc", "1", "0", go_dep, repository="guru")
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1070ctool\n{CATEGORY}/p1070cscc\n")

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


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


@pytest.mark.parametrize("binaries", [False, True])
def test_installed_build_dep_without_an_ebuild_does_not_pin_the_slot(
    emerge_binary, tmp_path, binaries
):
    """go moves to 0/2 with no slot conflict, and scc, which has no ebuild, is
    neither rebuilt nor refused. With binaries, go and tool come from PKGDIR."""
    env = _scenario(tmp_path, binaries)
    extra = ["--usepkg"] if binaries else []
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--newuse", "--with-bdeps=y", *extra, "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "slot conflict" not in out.lower(), out
    rows = _rows(run.stdout)
    text = "\n".join(rows)
    assert "p1070cgo-2" in text, out
    assert "p1070ctool-2" in text, out
    assert "p1070cgo-1" not in text, out
    assert "p1070cscc" not in text, out


@pytest.mark.parametrize("binaries", [False, True])
def test_without_deep_the_build_dep_of_a_package_without_ebuild_does_not_pin(
    emerge_binary, tmp_path, binaries
):
    """Without `--deep` the first walk's merges are the plan and no second walk
    can drop a hold. The installed BDEPEND of `p1070cscc` must not file a slot
    conflict there either: it did, the search masked go 2, then tool 2, and the
    plan came out empty with tool reported as "masked or don't exist"."""
    env = _scenario(tmp_path, binaries)
    extra = ["--usepkg"] if binaries else []
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update",
            "--newuse", "--with-bdeps=y", *extra, "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "slot conflict" not in out.lower(), out
    text = "\n".join(_rows(run.stdout))
    assert "p1070cgo-2" in text, out
    assert "p1070ctool-2" in text, out
    assert "p1070cscc" not in text, out
