"""Backlog #1077: a binary built against a sub-slot that only a binary
provides gives way when that provider cannot be merged.

Shape from the `@world` update behind `kde-plasma/kup` and `dev-libs/libgit2`
on the portuale container (2026-12-20):

- `p1077lib-1` (SLOT 0/1) is installed and is the only ebuild. The binhost
  also has `p1077lib-2` (SLOT 0/2), with no ebuild.
- `p1077app-1` needs `p1077lib:=`. The binhost has two builds: build 1 bound
  to `p1077lib:0/1=` and the newer build 2 bound to `p1077lib:0/2=`.
- `p1077tool-1` is installed with `<p1077lib-2:0/1=`: it holds the library
  at 1, and there is no route to 2.

`p1077lib-2` cannot be merged, so build 2 of the app would be left with an
unmet runtime dependency. The plan must take build 1 and must not list the
library. portuale used to read the binary-only `p1077lib-2` with an empty
sub-slot, so the pullers of `p1077lib:0/2=` matched no conflict instance, the
library update was dropped as skipped and build 2 stayed with a dangling
dependency. Expected from Portage 3.0.84 (`depgraph.py`,
`_slot_operator_unsatisfied_backtrack`: the built parent is masked and the
next build is taken; host run of 2026-12-20 gives `[binary rRg] kup-6.8.4-2`).
Charter property 1: every package that stays installed has its runtime
dependencies.
"""

import os
import subprocess

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
LIB = f"{CATEGORY}/p1077lib"


def _ebuild(repo, name, version, slot, rdepend="", keywords="amd64", iuse=""):
    """One tree ebuild with its md5-cache entry."""
    import hashlib

    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="{keywords}"\n'
        f'RDEPEND="{rdepend}"\nIUSE="{iuse}"\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DESCRIPTION={pf}\nEAPI=8\nIUSE={iuse}\nKEYWORDS={keywords}\nRDEPEND={rdepend}\n"
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, version, slot, rdepend="", build_id=None):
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
        "RDEPEND": rdepend,
        "repository": "t1077",
        "COUNTER": "1",
        "DESCRIPTION": pf,
    }
    if build_id is not None:
        fields["BUILD_ID"] = str(build_id)
        fields["BUILD_TIME"] = str(1000 + build_id)
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _stanza(name, version, build_id, slot, rdepend):
    """One binhost `Packages` stanza."""
    pf = f"{name}-{version}"
    return (
        f"BUILD_ID: {build_id}\nBUILD_TIME: {1000 + build_id}\n"
        f"CPV: {CATEGORY}/{pf}\nDEFINED_PHASES: -\nDESCRIPTION: {pf}\nEAPI: 8\n"
        f"IUSE:\nKEYWORDS: amd64\nPATH: {CATEGORY}/{name}/{pf}-{build_id}.gpkg.tar\n"
        f"RDEPEND: {rdepend}\nREPO: t1077\nSIZE: 1\nSLOT: {slot}\nUSE:\n"
    )


def _scenario(tmp_path, installed_app_build):
    """Config root, target root, empty PKGDIR, binhost and the environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    binhost = tmp_path / "binhost"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1077\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1077\n\n[t1077]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[t1077host]\nsync-uri = file://{binhost}\npriority = 1\n"
        f"location = {tmp_path / 'download'}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\nFEATURES="binpkg-multi-instance"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    _ebuild(repo, "p1077lib", "1", "0/1")
    _ebuild(repo, "p1077app", "1", "0", f"{LIB}:=")
    _ebuild(repo, "p1077tool", "1", "0", f"<{LIB}-2:=")
    write_repo_categories(repo)

    pkgdir.mkdir()
    binhost.mkdir()
    stanzas = [
        _stanza("p1077app", "1", 1, "0", f"{LIB}:0/1="),
        _stanza("p1077app", "1", 2, "0", f"{LIB}:0/2="),
        _stanza("p1077lib", "2", 1, "0/2", ""),
    ]
    (binhost / "Packages").write_text(
        f"VERSION: 0\nTIMESTAMP: 0\nPACKAGES: {len(stanzas)}\n\n" + "\n".join(stanzas)
    )

    _installed(root, "p1077lib", "1", "0/1")
    bound = "0/2" if installed_app_build == 2 else "0/1"
    _installed(root, "p1077app", "1", "0", f"{LIB}:{bound}=", installed_app_build)
    _installed(root, "p1077tool", "1", "0", f"<{LIB}-2:0/1=")
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1077app\n{CATEGORY}/p1077tool\n")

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


@pytest.mark.parametrize("installed_app_build", [1, 2])
def test_binary_bound_to_a_binary_only_sub_slot_gives_way(
    emerge_binary, tmp_path, installed_app_build
):
    """No library row, no sub-slot-less instance, and the app is never left
    on build 2; a broken installed build 2 is replaced by build 1."""
    env = _scenario(tmp_path, installed_app_build)
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--newuse", "--getbinpkg=y", "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "0/::" not in out, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert not [r for r in rows if "p1077lib" in r], out
    assert not [r for r in rows if "p1077app-1-2" in r], out
    app = [r for r in rows if "p1077app-1" in r]
    if installed_app_build == 2:
        assert len(app) == 1 and "p1077app-1-1" in app[0], out
    else:
        assert not app, out
